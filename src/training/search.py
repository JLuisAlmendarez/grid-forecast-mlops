"""Compara varios modelos y registra cada intento en MLflow.

No publica nada: el modelo que se entrena es el de params.yaml. Se compara con los 12 meses
anteriores al backtesting: elegir con los mismos meses con los que se reporta el error lo haría ver
mejor de lo que es.
"""
# pyright: basic

import argparse
import logging
import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import mlflow
import numpy as np
import pandas as pd
import yaml
from mlflow import MlflowClient
from mlflow.entities import Metric, Param, RunTag
from sklearn.compose import make_column_transformer
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from features.matrix import MODEL_COLUMNS, SCALE, model_matrix
from training.dataset import TARGET
from training.evaluate import summarize, windows
from training.model import load_params
from training.register import output_hashes

EXPERIMENT = "demand-forecaster-search"
TEMPERATURES = tuple(name for name in MODEL_COLUMNS if name.startswith("temp_"))

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Candidate:
    name: str
    family: str
    build: Callable[[], Any]
    params: dict[str, Any] = field(default_factory=dict[str, Any])
    without: tuple[str, ...] = ()  # columnas que no ve
    per_region: bool = False


def boosting(name: str, current: dict[str, Any], **changes: Any) -> Candidate:
    """El modelo de params.yaml con algunos cambios."""
    params: dict[str, Any] = {**current, **changes}
    options: dict[str, Any] = {**params, "early_stopping": False}  # ver training.model.fit
    return Candidate(name, "boosting", lambda: HistGradientBoostingRegressor(**options), params)


def linear(alpha: float) -> Any:
    """Lineal, pero con la hora y el día como categorías: en línea recta no tendrían sentido."""
    calendar = [MODEL_COLUMNS.index(name) for name in ("hour", "weekday")]
    numeric = [n for n in range(len(MODEL_COLUMNS)) if n not in calendar]
    return make_pipeline(
        make_column_transformer(
            (OneHotEncoder(handle_unknown="ignore"), calendar), (StandardScaler(), numeric)
        ),
        Ridge(alpha=alpha),
    )


def candidates(current: dict[str, Any]) -> list[Candidate]:
    forest = {"n_estimators": 200, "min_samples_leaf": 5, "max_features": 0.5, "random_state": 0}
    base = boosting("actual", current)
    return [
        base,
        Candidate("lineal", "lineal", lambda: linear(1.0), {"alpha": 1.0}),
        Candidate(
            "random-forest", "bosque", lambda: RandomForestRegressor(**forest, n_jobs=-1), forest
        ),
        boosting("200-iteraciones", current, max_iter=200),
        boosting("1200-iteraciones", current, max_iter=1200),
        boosting("aprende-lento", current, learning_rate=0.02, max_iter=1500),
        boosting("aprende-rapido", current, learning_rate=0.1, max_iter=300),
        boosting("31-hojas", current, max_leaf_nodes=31),
        boosting("127-hojas", current, max_leaf_nodes=127),
        boosting("hojas-de-20", current, min_samples_leaf=20),
        boosting("hojas-de-200", current, min_samples_leaf=200),
        boosting("error-cuadratico", current, loss="squared_error"),
        boosting("regularizado", current, l2_regularization=10.0),
        Candidate("sin-temperatura", "boosting", base.build, base.params, without=TEMPERATURES),
        Candidate("uno-por-region", "boosting", base.build, base.params, per_region=True),
    ]


def predict_month(candidate: Candidate, train: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    """Entrena con ``train`` y devuelve los MWh de ``test``, en su mismo orden."""
    keep = [n for n, name in enumerate(MODEL_COLUMNS) if name not in candidate.without]
    groups = sorted(test["region"].unique()) if candidate.per_region else [None]
    prediction = np.full(len(test), np.nan)
    for region in groups:
        rows = np.ones(len(test), bool) if region is None else (test["region"] == region).to_numpy()
        seen = train if region is None else train[train["region"] == region]
        ratio = seen[TARGET].to_numpy() / seen[SCALE].to_numpy()
        model = candidate.build().fit(model_matrix(seen)[:, keep], ratio)
        subset = test[rows]
        prediction[rows] = model.predict(model_matrix(subset)[:, keep]) * subset[SCALE].to_numpy()
    return prediction


def validation_start(first_month: str, months: int) -> str:
    """El primero de los ``months`` meses anteriores al backtesting."""
    return f"{pd.Timestamp(f'{first_month}-01') - pd.DateOffset(months=months):%Y-%m}"


def validate(
    candidate: Candidate, dataset: pd.DataFrame, first_month: str, months: int
) -> list[tuple[str, float, int]]:
    """Nombre, valor y paso de cada métrica. El paso es el mes; los totales van en 0."""
    start = time.perf_counter()
    results = [
        test.assign(month=month, prediction=predict_month(candidate, train, test))
        for month, train, test in windows(dataset, first_month, months)
    ]
    seconds = time.perf_counter() - start
    everything = pd.concat(results, ignore_index=True)
    total = summarize(everything)
    rows = [
        ("mape", total["mape_model"], 0),
        ("mae_mwh", total["mae_model"], 0),
        ("improvement_over_naive", total["improvement_over_naive"], 0),
        ("seconds", round(seconds, 1), 0),
    ]
    by_region = {str(c): summarize(g)["mape_model"] for c, g in everything.groupby("region")}
    rows += [(f"{code}_mape", value, 0) for code, value in by_region.items()]
    rows.append(("worst_region_mape", max(by_region.values()), 0))
    rows += [("monthly_mape", summarize(r)["mape_model"], n) for n, r in enumerate(results)]
    return rows


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for noisy in ("azure", "azureml"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="solo estas configuraciones; sin nombres, todas")
    names: list[str] = parser.parse_args().names

    params = load_params()
    chosen = [c for c in candidates(params["model"]) if not names or c.name in names]
    if not chosen:
        raise SystemExit(f"no hay ninguna configuración llamada {', '.join(names)}")
    months = params["backtest"]["months"]
    first_month = validation_start(params["backtest"]["first_month"], months)
    dataset = pd.read_parquet("data/training.parquet")
    data_md5 = output_hashes(yaml.safe_load(Path("dvc.lock").read_text()))["data/training.parquet"]
    commit = os.environ.get("GIT_COMMIT") or subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True
    )
    client = MlflowClient()
    mlflow.set_experiment(EXPERIMENT)
    for candidate in chosen:
        rows = validate(candidate, dataset, first_month, months)
        with mlflow.start_run(run_name=candidate.name) as run:
            shown = {
                "family": candidate.family,
                "per_region": candidate.per_region,
                "without": ",".join(candidate.without) or "nada",
                "validation": f"{months} meses desde {first_month}",
                **candidate.params,
            }
            client.log_batch(
                run.info.run_id,
                metrics=[Metric(n, float(v), run.info.start_time, step) for n, v, step in rows],
                params=[Param(name, str(value)) for name, value in shown.items()],
                tags=[RunTag("data_md5", data_md5), RunTag("git_commit", commit.strip())],
            )
        values = {name: value for name, value, _ in rows}
        log.info(
            "%-18s MAPE %.3f%%  peor región %.2f%%  %.0f s",
            candidate.name,
            values["mape"],
            values["worst_region_mape"],
            values["seconds"],
        )


if __name__ == "__main__":
    main()
