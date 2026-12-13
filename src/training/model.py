"""El modelo y sus parámetros."""
# pyright: basic
# scikit-learn no publica tipos completos.

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from sklearn.ensemble import HistGradientBoostingRegressor

from features.matrix import SCALE, model_matrix
from training.dataset import TARGET


def load_params(path: Path = Path("params.yaml")) -> dict[str, Any]:
    return yaml.safe_load(path.read_text())


def fit(dataset: pd.DataFrame, params: dict[str, Any]) -> HistGradientBoostingRegressor:
    # Sin early stopping: scikit-learn aparta su validación al azar, y eso mezcla pasado y futuro.
    options: dict[str, Any] = {**params, "early_stopping": False}
    model = HistGradientBoostingRegressor(**options)
    ratio = dataset[TARGET].to_numpy() / dataset[SCALE].to_numpy()
    return model.fit(model_matrix(dataset), ratio)


def predict(model: HistGradientBoostingRegressor, dataset: pd.DataFrame) -> np.ndarray:
    """Predicción en MWh."""
    return model.predict(model_matrix(dataset)) * dataset[SCALE].to_numpy()
