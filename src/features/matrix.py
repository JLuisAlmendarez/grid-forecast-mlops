"""Entrada del modelo: la misma transformación al entrenar y al servir."""

import numpy as np
import pandas as pd

from features.regions import REGIONS

# El modelo predice la razón entre la demanda y este nivel, no MWh.
SCALE = "demand_same_hour_avg_7d"

_RELATIVE = ("demand_lag_48h", "demand_lag_168h", "demand_last", "demand_avg_24h", "demand_max_24h")
_AS_IS = (
    SCALE,
    "temp_fc_c",
    "temp_fc_max_day",
    "temp_fc_min_day",
    "hour",
    "weekday",
    "is_holiday",
    "day_of_year",
)

MODEL_COLUMNS: tuple[str, ...] = (
    *(f"{name}_ratio" for name in _RELATIVE),
    *_AS_IS,
    *(f"region_{code}" for code in REGIONS),
)


def model_matrix(features: pd.DataFrame) -> np.ndarray:
    """Matriz float32 (lo que usa ONNX) con las columnas de ``MODEL_COLUMNS``, en ese orden.

    Las demandas van divididas entre el nivel de la región para que los patrones no dependan de su
    tamaño.
    """
    scale = features[SCALE].to_numpy(dtype=float)
    columns = [features[name].to_numpy(dtype=float) / scale for name in _RELATIVE]
    columns += [features[name].to_numpy(dtype=float) for name in _AS_IS]
    columns += [(features["region"] == code).to_numpy(dtype=float) for code in REGIONS]
    return np.column_stack(columns).astype(np.float32)
