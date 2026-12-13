"""Esquemas de los datos: tipos, rangos y llaves. Si algo no cumple, no se escribe.

``quality`` busca horas raras dentro de la demanda; aquí se revisa la tabla que sale.
"""
# pyright: basic
# pandera no publica tipos completos.

import pandas as pd
import pandera.pandas as pa

from features.compute import FEATURE_COLUMNS, HORIZON, PUBLICATION_LAG
from features.regions import REGIONS

UTC = pd.DatetimeTZDtype("us", "UTC")
# Los récords de Estados Unidos continental son -57 y 57 °C.
TEMPERATURE = pa.Check.in_range(-60, 60)

_REGION = pa.Column(str, pa.Check.isin(list(REGIONS)))
_MWH = pa.Column(float, pa.Check.gt(0))
_TEMPERATURE = pa.Column(float, TEMPERATURE)

_FEATURES = {
    "region": _REGION,
    "target_hour": pa.Column(UTC, coerce=True),
    "data_hour": pa.Column(UTC, coerce=True),
    **{name: _MWH for name in FEATURE_COLUMNS if name.startswith("demand_")},
    **{name: _TEMPERATURE for name in FEATURE_COLUMNS if name.startswith("temp_")},
    "hour": pa.Column("int32", pa.Check.in_range(0, 23)),
    "weekday": pa.Column("int32", pa.Check.in_range(0, 6)),
    "is_holiday": pa.Column("int64", pa.Check.isin([0, 1])),
    "day_of_year": pa.Column("int32", pa.Check.in_range(1, 366)),
}


def _no_future_data(frame: pd.DataFrame) -> "pd.Series[bool]":
    return frame["target_hour"] - frame["data_hour"] >= HORIZON + PUBLICATION_LAG


_NO_LEAKAGE = pa.Check(_no_future_data, error="data_hour es posterior a lo publicado al predecir")

# Lo que el feature-job escribe en Redis y en Parquet.
FEATURES = pa.DataFrameSchema(
    _FEATURES, checks=_NO_LEAKAGE, strict=True, unique=["region", "target_hour"]
)

# data/training.parquet. La EIA no siempre publica su propio pronóstico.
TRAINING = pa.DataFrameSchema(
    {
        "issue_time": pa.Column(UTC, coerce=True),
        **_FEATURES,
        "demand_mwh": _MWH,
        "eia_forecast_mwh": pa.Column(float, pa.Check.gt(0), nullable=True),
    },
    checks=_NO_LEAKAGE,
    strict=True,
    unique=["region", "target_hour"],
)

# La historia cruda trae huecos y valores imposibles que quality.clean_history quita después, así
# que aquí solo se revisan la forma y las llaves.
DEMAND_HISTORY = pa.DataFrameSchema(
    {
        "hour": pa.Column(UTC, coerce=True),
        "region": _REGION,
        "demand_mwh": pa.Column(float, nullable=True),
        "eia_forecast_mwh": pa.Column(float, nullable=True),
    },
    strict=True,
    unique=["region", "hour"],
)
TEMPERATURE_HISTORY = pa.DataFrameSchema(
    {
        "hour": pa.Column(UTC, coerce=True),
        "region": _REGION,
        "temp_lead_1d": pa.Column(float, TEMPERATURE, nullable=True),
        "temp_lead_2d": pa.Column(float, TEMPERATURE, nullable=True),
    },
    strict=True,
    unique=["region", "hour"],
)


def problems(frame: pd.DataFrame, schema: pa.DataFrameSchema) -> list[str]:
    """Todo lo que no cumple, no solo lo primero; lista vacía significa que se puede escribir."""
    try:
        # pandera no sabe reportar repetidos si el índice también se repite.
        schema.validate(frame.reset_index(drop=True), lazy=True)
    except pa.errors.SchemaErrors as error:
        cases = error.failure_cases[["column", "check", "failure_case"]].astype(str)
        return [f"{c}: {k} ({v})" for c, k, v in cases.itertuples(index=False)]
    return []
