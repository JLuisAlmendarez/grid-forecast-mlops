"""Etapa ``export``: revisa las métricas, convierte a ONNX y comprueba la paridad."""
# pyright: basic
# skl2onnx y onnxruntime no publican tipos.

import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import onnxruntime as ort
import pandas as pd
from skl2onnx import to_onnx

from features.compute import FEATURE_VERSION
from features.matrix import MODEL_COLUMNS, model_matrix
from training.dataset import TARGET
from training.evaluate import windows
from training.model import load_params, predict


def check_metrics(metrics: dict[str, Any], min_improvement: float) -> None:
    """El mínimo se exige en cada región: un buen promedio puede esconder una región mala."""
    failing = {
        code: values["improvement_over_naive"]
        for code, values in metrics["regions"].items()
        if values["improvement_over_naive"] < min_improvement
    }
    if failing:
        raise SystemExit(f"no mejoran {min_improvement:.0%} a la regla ingenua: {failing}")


def check_plausible(results: pd.DataFrame) -> None:
    """Ninguna predicción del backtest se aleja mucho de lo que la región ha consumido."""
    for code, group in results.groupby("region"):
        low, high = group[TARGET].min() * 0.5, group[TARGET].max() * 1.5
        outside = group[~group["prediction"].between(low, high)]
        if len(outside):
            raise SystemExit(
                f"{code}: {len(outside)} predicciones fuera de {low:.0f}-{high:.0f} MWh"
            )


def convert(model: Any, trained_until: str) -> bytes:
    sample = np.zeros((1, len(MODEL_COLUMNS)), dtype=np.float32)
    proto: Any = to_onnx(model, sample)
    metadata = {
        "feature_version": FEATURE_VERSION,
        "columns": json.dumps(MODEL_COLUMNS),
        "trained_until": trained_until,
    }
    for key, value in metadata.items():
        entry = proto.metadata_props.add()
        entry.key, entry.value = key, value
    return proto.SerializeToString()


def max_relative_difference(model: Any, onnx: bytes, matrix: np.ndarray) -> float:
    session = ort.InferenceSession(onnx, providers=["CPUExecutionProvider"])
    served = np.asarray(session.run(None, {session.get_inputs()[0].name: matrix})[0]).ravel()
    expected = model.predict(matrix)
    return float(np.max(np.abs(served - expected) / np.abs(expected)))


def main() -> None:
    params = load_params()
    limits = params["validation"]
    check_metrics(
        json.loads(Path("metrics.json").read_text()), limits["min_improvement_over_naive"]
    )

    dataset = pd.read_parquet("data/training.parquet")
    model = joblib.load("models/model.joblib")
    onnx = convert(model, dataset["target_hour"].max().isoformat())

    test = pd.concat([month for _, _, month in windows(dataset, **params["backtest"])])
    check_plausible(test.assign(prediction=predict(model, test)))
    difference = max_relative_difference(model, onnx, model_matrix(test))
    print(f"diferencia relativa máxima entre scikit-learn y ONNX: {difference:.2e}")
    if difference > limits["max_onnx_relative_difference"]:
        raise SystemExit("ONNX no da las mismas predicciones que scikit-learn")
    Path("models/model.onnx").write_bytes(onnx)


if __name__ == "__main__":
    main()
