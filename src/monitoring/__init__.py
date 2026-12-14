"""Vigila con Evidently que las features que se sirven se parezcan a las del entrenamiento."""

import os

import pandas.core.dtypes.common as _pandas_common
from pandas.api.types import pandas_dtype

# Evidently manda estadísticas de uso si no se le pide lo contrario.
os.environ.setdefault("DO_NOT_TRACK", "1")

# Evidently 0.7 importa una función que pandas 3 quitó; solo la usa en una prueba de tipos que
# aquí no se corre. Se puede borrar cuando Evidently soporte pandas 3.
if not hasattr(_pandas_common, "infer_dtype_from_object"):
    _pandas_common.infer_dtype_from_object = lambda dtype: pandas_dtype(dtype).type  # pyright: ignore
