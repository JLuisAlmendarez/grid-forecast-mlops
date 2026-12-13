"""El modelo en ONNX. Al cargarlo se comprueba que espera las mismas features que publica el job."""
# pyright: basic
# onnxruntime no publica tipos.

import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
import pandas as pd

from features.compute import FEATURE_VERSION
from features.matrix import MODEL_COLUMNS, SCALE, model_matrix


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

    def predict(self, region: str, features: dict[str, float]) -> float:
        """Demanda en MWh. El modelo predice la razón contra el nivel reciente de la región."""
        row = pd.DataFrame([{**features, "region": region}])
        ratio = np.asarray(self._session.run(None, {self._input: model_matrix(row)})[0]).item()
        return float(ratio * features[SCALE])
