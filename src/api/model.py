"""El modelo en ONNX. Al cargarlo se comprueba que espera las mismas features que publica el job."""
# pyright: basic
# onnxruntime no publica tipos.

import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
from opentelemetry import trace

from features.compute import FEATURE_VERSION
from features.matrix import MODEL_COLUMNS, SCALE

tracer = trace.get_tracer(__name__)


def model_row(region: str, features: dict[str, float]) -> np.ndarray:
    """Una fila igual a la de ``features.matrix.model_matrix``, sin pandas.

    Con una tabla de una sola fila, pandas usaba más de la mitad del tiempo de cada request. Una
    prueba de contrato exige que las dos den lo mismo.
    """

    def value(column: str) -> float:
        if column.startswith("region_"):
            return float(column == f"region_{region}")
        if column.endswith("_ratio"):
            return features[column.removesuffix("_ratio")] / features[SCALE]
        return features[column]

    return np.array([[value(column) for column in MODEL_COLUMNS]], dtype=np.float32)


class IncompatibleModelError(RuntimeError):
    """El archivo no trae versión o fue entrenado con otras features."""


class Model:
    def __init__(self, path: Path) -> None:
        options = ort.SessionOptions()
        # Una fila por request: más hilos solo compiten entre sí por la CPU del pod.
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self._input = self._session.get_inputs()[0].name

        metadata = self._session.get_modelmeta().custom_metadata_map
        self.version: str = metadata.get("model_version", "")
        if not self.version:
            raise IncompatibleModelError("el modelo no trae model_version")
        if metadata.get("feature_version") != FEATURE_VERSION:
            raise IncompatibleModelError(
                f"el modelo usa la versión {metadata.get('feature_version')} de las features "
                f"y la API la {FEATURE_VERSION}"
            )
        if tuple(json.loads(metadata.get("columns", "[]"))) != MODEL_COLUMNS:
            raise IncompatibleModelError("las columnas del modelo no son las de la API")

        # El error esperado por región; la alerta de drift lo compara con el real.
        self.backtest_mape: dict[str, float] = json.loads(metadata.get("backtest_mape", "{}"))

    def predict(self, region: str, features: dict[str, float]) -> float:
        """Demanda en MWh. El modelo predice la razón contra el nivel reciente de la región."""
        row = model_row(region, features)
        with tracer.start_as_current_span("inferencia", attributes={"region": region}):
            ratio = np.asarray(self._session.run(None, {self._input: row})[0]).item()
        return float(ratio * features[SCALE])
