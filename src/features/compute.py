"""Features para pronosticar la demanda de una región 24 horas adelante.

Tiempos, siempre en UTC y en horas cerradas:

- ``issue``: momento en que se predice.
- ``target``: hora pronosticada, ``issue + 24 h``.
- ``data_hour``: última hora de demanda usada. La EIA publica con unas 1.5 h de retraso,
  así que nunca es posterior a ``issue - 2 h``, ni al entrenar ni al servir.
"""

from typing import cast

import holidays
import numpy as np
import pandas as pd

from features.regions import Region

FEATURE_VERSION = "1"

HORIZON = pd.Timedelta(hours=24)
PUBLICATION_LAG = pd.Timedelta(hours=2)
WINDOW_HOURS = 24
# Misma hora del objetivo, de 2 a 7 días atrás. El lag de 24 h no existe al predecir.
SAME_HOUR_LAGS = (48, 72, 96, 120, 144, 168)

FEATURE_COLUMNS: tuple[str, ...] = (
    "demand_lag_48h",
    "demand_lag_168h",
    "demand_same_hour_avg_7d",
    "demand_last",
    "demand_avg_24h",
    "demand_max_24h",
    "temp_fc_c",
    "temp_fc_max_day",
    "temp_fc_min_day",
    "hour",
    "weekday",
    "is_holiday",
    "day_of_year",
)

# Pronósticos de temperatura por antelación. Al servir, ambas columnas son el pronóstico vigente.
TEMP_LEAD_1D = "temp_lead_1d"
TEMP_LEAD_2D = "temp_lead_2d"


def required_hours(issue: pd.Timestamp, data_hour: pd.Timestamp) -> pd.DatetimeIndex:
    """Horas de demanda de las que dependen las features de ``issue``."""
    window = pd.date_range(end=data_hour, periods=WINDOW_HOURS, freq="h")
    lags = pd.DatetimeIndex([issue + HORIZON - pd.Timedelta(hours=h) for h in SAME_HOUR_LAGS])
    return window.union(lags)


def compute_features(
    demand: pd.Series,
    temperature: pd.DataFrame,
    region: Region,
    issues: pd.DatetimeIndex,
    data_hours: pd.DatetimeIndex | None = None,
) -> pd.DataFrame:
    """Calcula una fila de features por cada ``issue``.

    ``demand`` y ``temperature`` van indexadas por hora en UTC. Un hueco en los datos que necesita
    una feature la deja en NaN; nunca se rellena. ``data_hours`` permite que el job use una hora
    más vieja cuando la EIA se atrasa.
    """
    if data_hours is None:
        data_hours = issues - PUBLICATION_LAG
    if bool((data_hours > issues - PUBLICATION_LAG).any()):
        raise ValueError("data_hour es posterior a lo que la EIA ya publicó al predecir")

    targets = issues + HORIZON
    same_hour = np.column_stack(
        [_at(demand, targets - pd.Timedelta(hours=h)) for h in SAME_HOUR_LAGS]
    )
    window = np.column_stack(
        [_at(demand, data_hours - pd.Timedelta(hours=h)) for h in range(WINDOW_HOURS)]
    )
    temp_target, temp_max, temp_min = _temperature(temperature, region, targets)

    local = targets.tz_convert(region.timezone)
    holiday_dates = holidays.country_holidays("US", years=sorted(set(local.year)))

    return pd.DataFrame(
        {
            "region": region.code,
            "target_hour": targets,
            "data_hour": data_hours,
            "demand_lag_48h": same_hour[:, 0],
            "demand_lag_168h": same_hour[:, -1],
            "demand_same_hour_avg_7d": same_hour.mean(axis=1),
            "demand_last": window[:, 0],
            "demand_avg_24h": window.mean(axis=1),
            "demand_max_24h": window.max(axis=1),
            "temp_fc_c": temp_target,
            "temp_fc_max_day": temp_max,
            "temp_fc_min_day": temp_min,
            "hour": local.hour,
            "weekday": local.day_of_week,
            "is_holiday": [int(day in holiday_dates) for day in local.date],
            "day_of_year": local.day_of_year,
        },
        index=issues.rename("issue_time"),
    )


def _at(series: pd.Series, hours: pd.DatetimeIndex) -> np.ndarray:
    return cast("np.ndarray", series.reindex(hours).to_numpy(dtype=float))


def _temperature(
    temperature: pd.DataFrame, region: Region, targets: pd.DatetimeIndex
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Temperatura de la hora objetivo, y máxima y mínima de su día local.

    Para las horas del día posteriores al objetivo, el pronóstico con 1 día de antelación se emitió
    después de predecir: usarlo sería leakage, así que se toma el de 2 días.
    """
    target_day = np.asarray(targets.tz_convert(region.timezone).date)
    offsets = range(-24, 25)  # cubre también el día de 25 horas del cambio de horario
    values: list[np.ndarray] = []
    same_day: list[np.ndarray] = []
    for offset in offsets:
        hours = targets + pd.Timedelta(hours=offset)
        column = TEMP_LEAD_1D if offset <= 0 else TEMP_LEAD_2D
        values.append(_at(temperature[column], hours))
        same_day.append(np.asarray(hours.tz_convert(region.timezone).date) == target_day)

    matrix = np.column_stack(values)
    mask = np.column_stack(same_day)
    # Un NaN dentro del día se propaga: un día incompleto no tiene máxima ni mínima.
    return (
        matrix[:, offsets.index(0)],
        np.where(mask, matrix, -np.inf).max(axis=1),
        np.where(mask, matrix, np.inf).min(axis=1),
    )
