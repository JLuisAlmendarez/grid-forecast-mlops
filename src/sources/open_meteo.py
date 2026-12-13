"""Pronóstico de temperatura de Open-Meteo: el vigente y el que existía en el pasado."""

from typing import Any, cast

import httpx
import pandas as pd

from features.compute import TEMP_LEAD_1D, TEMP_LEAD_2D
from features.regions import Region
from sources.http import SourceError, get_json

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
# La API de "historical forecast" pega las primeras horas de cada corrida, o sea pronósticos casi
# sin antelación. La de "previous runs" da el que se había emitido 1 o 2 días antes.
PREVIOUS_RUNS_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
# Modelo fijo, para que entrenamiento y producción usen el mismo.
MODEL = "gfs_seamless"


class OpenMeteoClient:
    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def forecast(self, region: Region) -> pd.DataFrame:
        """Pronóstico vigente, en las dos columnas de antelación que esperan las features."""
        hourly = self._hourly(
            FORECAST_URL,
            region,
            [("hourly", "temperature_2m"), ("past_days", "1"), ("forecast_days", "4")],
        )
        current = _column(hourly, "temperature_2m")
        return pd.DataFrame({TEMP_LEAD_1D: current, TEMP_LEAD_2D: current})

    def previous_runs(self, region: Region, start: str, end: str) -> pd.DataFrame:
        """Pronósticos emitidos 1 y 2 días antes de cada hora, entre dos fechas (YYYY-MM-DD)."""
        hourly = self._hourly(
            PREVIOUS_RUNS_URL,
            region,
            [
                ("hourly", "temperature_2m_previous_day1,temperature_2m_previous_day2"),
                ("start_date", start),
                ("end_date", end),
            ],
        )
        return pd.DataFrame(
            {
                TEMP_LEAD_1D: _column(hourly, "temperature_2m_previous_day1"),
                TEMP_LEAD_2D: _column(hourly, "temperature_2m_previous_day2"),
            }
        )

    def _hourly(self, url: str, region: Region, params: list[tuple[str, str]]) -> dict[str, Any]:
        place = [("latitude", str(region.latitude)), ("longitude", str(region.longitude))]
        body = get_json(
            self._client, url, [*place, *params, ("models", MODEL), ("timezone", "UTC")]
        )
        if "hourly" not in body:
            raise SourceError("Open-Meteo: la respuesta cambió de formato")
        return body["hourly"]


def _column(hourly: dict[str, Any], name: str) -> pd.Series:
    if name not in hourly:
        raise SourceError(f"Open-Meteo: falta {name}")
    hours = pd.DatetimeIndex(pd.to_datetime(cast("list[str]", hourly["time"]), utc=True))
    values = cast("list[float]", hourly[name])
    return pd.Series(values, index=hours, dtype=float)
