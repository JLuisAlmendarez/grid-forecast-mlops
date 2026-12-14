"""Registra en MLflow el modelo que produjo ``dvc repro`` y lo deja como champion.

Corre después de ``export``, que ya revisó métricas, rango y paridad: si esto corre, el modelo es
válido. Necesita MLFLOW_TRACKING_URI y GIT_COMMIT.
"""
# pyright: basic

import json
import logging
import os
import tempfile
import warnings
from pathlib import Path
from typing import Any

import joblib
import matplotlib
import mlflow
import pandas as pd
import yaml
from matplotlib import pyplot as plt
from mlflow import MlflowClient
from mlflow.entities import Metric, Param, RunTag
from mlflow.exceptions import MlflowException
from mlflow.store.artifact.artifact_repository_registry import get_artifact_repository
from sklearn.inspection import permutation_importance

from features.compute import FEATURE_COLUMNS, FEATURE_VERSION
from features.matrix import MODEL_COLUMNS, SCALE, model_matrix
from features.regions import REGIONS
from monitoring.drift import build_reference, compare
from training.dataset import TARGET
from training.evaluate import windows
from training.model import load_params

EXPERIMENT = "demand-forecaster"
MODEL = "demand-forecaster"
# Azure ML no acepta los alias de MLflow: el champion es una etiqueta del modelo con su versión.
CHAMPION = "champion"
# Contra esto compara el job de drift las features que se sirven.
REFERENCE_ARTIFACT = "monitoring/reference.parquet"

log = logging.getLogger(__name__)


def output_hashes(lock: dict[str, Any]) -> dict[str, str]:
    """El hash que DVC le dio a cada archivo: identifica los datos y el modelo exactos."""
    return {
        out["path"]: out["md5"]
        for stage in lock["stages"].values()
        for out in stage.get("outs", [])
    }


def run_params(params: dict[str, Any]) -> dict[str, str]:
    flat = {
        f"{section}.{name}": str(value)
        for section in ("history", "model", "backtest", "validation")
        for name, value in params[section].items()
    }
    return flat | {"regions": ",".join(REGIONS), "features": ",".join(FEATURE_COLUMNS)}


def run_metrics(metrics: dict[str, Any], backtest: pd.DataFrame) -> list[tuple[str, float, int]]:
    """Nombre, valor y paso. El paso es el mes del backtest, de 0 a 11; los totales van en 0."""
    rows = [(name, float(value), 0) for name, value in metrics["overall"].items()]
    for code, values in metrics["regions"].items():
        rows += [(f"{code}_{name}", float(value), 0) for name, value in values.items()]
    steps = {month: step for step, month in enumerate(sorted(backtest["month"].unique()))}
    for row in backtest.to_dict("records"):
        rows += [
            (f"{row['region']}_monthly_{name}", float(row[name]), steps[row["month"]])
            for name in ("mape_model", "mape_naive", "mape_eia")
        ]
    return rows


def champion(client: MlflowClient) -> Any | None:
    """La versión champion, o None si todavía no hay modelo registrado."""
    try:
        version = client.get_registered_model(MODEL).tags.get(CHAMPION)
    except MlflowException as error:
        if error.error_code != "RESOURCE_DOES_NOT_EXIST":
            raise
        return None
    return client.get_model_version(MODEL, version) if version else None


def plot_backtest(backtest: pd.DataFrame, path: Path) -> None:
    figure, axes = plt.subplots(len(REGIONS), 1, figsize=(9, 12), sharex=True, layout="constrained")
    series = {
        "mape_naive": ("Regla ingenua", "#9aa0a6"),
        "mape_eia": ("EIA", "#e8710a"),
        "mape_model": ("Modelo", "#1a73e8"),
    }
    for axis, (code, group) in zip(axes, backtest.groupby("region"), strict=True):
        for column, (label, color) in series.items():
            axis.plot(
                pd.to_datetime(group["month"]),
                group[column],
                label=label,
                color=color,
                marker="o",
                ms=3,
            )
        axis.set_title(str(code), loc="left")
        axis.set_ylim(bottom=0)
        axis.grid(alpha=0.3)
    figure.legend(*axes[0].get_legend_handles_labels(), ncols=3, loc="outside upper right")
    axes[-1].tick_params(axis="x", rotation=45)
    figure.supylabel("MAPE (%)")
    figure.savefig(path, dpi=120)
    plt.close(figure)


def plot_importance(model: Any, sample: pd.DataFrame, path: Path) -> None:
    """Cuánto empeora el error al revolver cada columna, en el último mes del backtest."""
    ratio = sample[TARGET].to_numpy() / sample[SCALE].to_numpy()
    result: Any = permutation_importance(
        model,
        model_matrix(sample),
        ratio,
        scoring="neg_mean_absolute_percentage_error",
        n_repeats=5,
        random_state=0,
    )
    table = pd.Series(result.importances_mean * 100, index=list(MODEL_COLUMNS)).sort_values()
    figure, axis = plt.subplots(figsize=(8, 6), layout="constrained")
    axis.barh(table.index, table.to_numpy(), color="#1a73e8")
    axis.set_xlabel("Aumento del MAPE al revolver la columna (puntos)")
    figure.savefig(path, dpi=120)
    plt.close(figure)


def register(client: MlflowClient, commit: str) -> tuple[str, bool]:
    """Devuelve la versión champion y si es nueva. Si el modelo no cambió, no crea otra."""
    hashes = output_hashes(yaml.safe_load(Path("dvc.lock").read_text()))
    current = champion(client)
    if current and current.tags.get("model_md5") == hashes["models/model.onnx"]:
        log.info("el modelo no cambió: sigue la versión %s", current.version)
        if not has_reference(client, current.run_id):
            # Versiones registradas antes de que existiera el monitoreo.
            with tempfile.TemporaryDirectory() as folder:
                log_reference(client, current.run_id, Path(folder))
        return str(current.version), False

    params = load_params()
    metrics = json.loads(Path("metrics.json").read_text())
    backtest = pd.read_csv("reports/backtest.csv")
    tags = {
        "git_commit": commit,
        "feature_version": FEATURE_VERSION,
        "data_md5": hashes["data/training.parquet"],
        "model_md5": hashes["models/model.onnx"],
    }

    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=commit[:7]) as run, tempfile.TemporaryDirectory() as folder:
        run_id = run.info.run_id
        client.log_batch(
            run_id,
            metrics=[
                Metric(name, value, run.info.start_time, step)
                for name, value, step in run_metrics(metrics, backtest)
            ],
            params=[Param(name, value) for name, value in run_params(params).items()],
            tags=[RunTag(name, value) for name, value in tags.items()],
        )
        dataset = pd.read_parquet("data/training.parquet")
        *_, (_, _, last_month) = windows(dataset, **params["backtest"])
        plots = Path(folder)
        plot_backtest(backtest, plots / "backtest.png")
        plot_importance(
            joblib.load("models/model.joblib"), last_month, plots / "feature_importance.png"
        )
        mlflow.log_artifacts(folder, "plots")
        for file in ("dvc.lock", "params.yaml", "metrics.json", "reports/backtest.csv"):
            mlflow.log_artifact(file, "pipeline")
        for file in ("models/model.joblib", "models/model.onnx"):
            mlflow.log_artifact(file, "model")
        reference = log_reference(client, run_id, plots)
        if current:
            log_training_drift(client, run_id, reference, current.run_id, plots)

    if current is None:
        _ensure_model(client)
    version = client.create_model_version(
        MODEL, f"{run.info.artifact_uri}/model", run_id, tags=tags
    )
    # Al final: si algo de arriba falla, el champion sigue siendo el anterior.
    client.set_registered_model_tag(MODEL, CHAMPION, version.version)
    log.info("registrada la versión %s", version.version)
    return str(version.version), True


def _artifacts(client: MlflowClient, run_id: str) -> Any:
    """Sin pasar por ``client.list_artifacts``, que consulta una API que Azure ML no tiene."""
    return get_artifact_repository(client.get_run(run_id).info.artifact_uri or "")


def has_reference(client: MlflowClient, run_id: str) -> bool:
    files = _artifacts(client, run_id).list_artifacts("monitoring")
    return any(file.path == REFERENCE_ARTIFACT for file in files)


def log_reference(client: MlflowClient, run_id: str, folder: Path) -> pd.DataFrame:
    reference = build_reference(
        pd.read_parquet("data/training.parquet"), joblib.load("models/model.joblib")
    )
    file = folder / Path(REFERENCE_ARTIFACT).name
    reference.to_parquet(file, index=False)
    client.log_artifact(run_id, str(file), "monitoring")
    return reference


def log_training_drift(
    client: MlflowClient, run_id: str, reference: pd.DataFrame, previous_run: str, folder: Path
) -> None:
    """Compara los datos con los que se entrenó contra los del champion anterior."""
    if not has_reference(client, previous_run):
        return
    target = folder / "previous"
    target.mkdir()
    previous = _artifacts(client, previous_run).download_artifacts(REFERENCE_ARTIFACT, str(target))
    result = compare(reference, pd.read_parquet(previous))
    file = folder / "training_drift.html"
    file.write_text(result.html)
    client.log_artifact(run_id, str(file), "monitoring")
    log.info("columnas con drift contra el champion anterior: %.0f%%", result.share * 100)


def _ensure_model(client: MlflowClient) -> None:
    try:
        client.create_registered_model(MODEL)
    except MlflowException as error:
        if error.error_code != "RESOURCE_ALREADY_EXISTS":
            raise


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for noisy in ("azure", "azureml"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    warnings.filterwarnings("ignore", category=UserWarning, module="sklearn")
    matplotlib.use("Agg")
    version, is_new = register(MlflowClient(), os.environ["GIT_COMMIT"])
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a") as file:
            file.write(f"version={version}\nnew_version={str(is_new).lower()}\n")


if __name__ == "__main__":
    main()
