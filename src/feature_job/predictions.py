"""Seguimiento de las predicciones: pedirlas, guardarlas y medir su error con la demanda real."""

import logging
from collections.abc import Iterable, Mapping

import httpx
import pandas as pd

from feature_job.stores import (
    ERROR_KEY,
    HOURS_24H_KEY,
    MAPE_24H_KEY,
    OfflineStore,
    OnlineStore,
)

log = logging.getLogger(__name__)

WINDOW = pd.Timedelta(hours=24)
# Más que la hora entre corridas, por si una se atrasa. Copiar de más no duplica.
COPY_WINDOW = pd.Timedelta(hours=3)


def request_predictions(http: httpx.Client, api_url: str, regions: Iterable[str]) -> int:
    """Pide una predicción por región, para medir el error aunque nadie use la API a esa hora.

    Si la API no responde, el job sigue: su trabajo son las features.
    """
    done = 0
    for region in regions:
        try:
            http.get(f"{api_url}/predict/{region}", timeout=5).raise_for_status()
            done += 1
        except httpx.HTTPError as error:
            log.warning("la API no respondió", extra={"region": region, "reason": str(error)})
    return done


def track(
    now: pd.Timestamp,
    demand: Mapping[str, pd.Series],
    online: OnlineStore,
    offline: OfflineStore,
) -> None:
    """Copia las predicciones nuevas a Parquet y publica el error de las que ya se cumplieron.

    Se leen de Parquet y no de Redis porque la predicción se hizo 24 horas antes, quizá en un
    clúster que ya se destruyó.
    """
    offline.write_predictions(online.predictions(now - COPY_WINDOW))
    predictions = offline.read_predictions(now - 2 * WINDOW, now)

    latest: dict[str, float] = {}
    mape: dict[str, float] = {}
    hours: dict[str, float] = {}
    for region, series in demand.items():
        errors = absolute_pct_errors(predictions[predictions["region"] == region], series)
        if errors.empty:
            continue
        latest[region] = float(errors.iloc[-1])
        mape[region] = float(errors.mean())
        hours[region] = float(len(errors))
        log.info(
            "error de las predicciones",
            extra={"region": region, "mape_24h": round(mape[region], 2), "hours": len(errors)},
        )
    online.replace_metric(ERROR_KEY, latest)
    online.replace_metric(MAPE_24H_KEY, mape)
    online.replace_metric(HOURS_24H_KEY, hours)


def absolute_pct_errors(predictions: pd.DataFrame, demand: pd.Series) -> pd.Series:
    """Error (%) de cada hora ya cumplida dentro de las últimas 24 publicadas, en orden."""
    actual = demand[demand > 0].dropna()
    if actual.empty or predictions.empty:
        return pd.Series(dtype=float)
    actual = actual[actual.index > actual.index.max() - WINDOW]
    predicted = predictions.set_index("target_hour")["demand_mwh"]
    both = pd.concat({"actual": actual, "predicted": predicted}, axis=1).dropna().sort_index()
    return (both["predicted"] - both["actual"]).abs() / both["actual"] * 100
