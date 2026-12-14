"""Entrypoint del CronJob. Se configura con variables de entorno."""

import logging
import os
import sys
from typing import Any

import httpx
import pandas as pd
import redis
from opentelemetry import trace

from feature_job.job import run
from feature_job.predictions import request_predictions, track
from feature_job.stores import OfflineStore, OnlineStore
from features.regions import REGIONS
from sources.eia import EiaClient
from sources.open_meteo import OpenMeteoClient
from telemetry import configure

log = logging.getLogger(__name__)


def storage_options(uri: str) -> dict[str, Any]:
    """En Azure entra con Workload Identity: con anon=False, adlfs usa DefaultAzureCredential."""
    if not uri.startswith("abfs"):
        return {}
    return {"account_name": os.environ["AZURE_STORAGE_ACCOUNT"], "anon": False}


def main() -> int:
    flush = configure("feature-job")
    offline_uri = os.environ["OFFLINE_URI"]
    api_url = os.environ.get("API_URL")
    try:
        with (
            trace.get_tracer(__name__).start_as_current_span("feature-job"),
            httpx.Client(timeout=30) as http,
            redis.Redis.from_url(os.environ["REDIS_URL"]) as client,  # pyright: ignore[reportUnknownMemberType],
        ):
            now = pd.Timestamp.now("UTC")
            online = OnlineStore(client)
            offline = OfflineStore(offline_uri, **storage_options(offline_uri))
            result = run(
                now,
                REGIONS.values(),
                EiaClient(http, os.environ["EIA_API_KEY"]),
                OpenMeteoClient(http),
                online,
                offline,
            )
            if api_url:
                request_predictions(http, api_url, result.written)
            try:
                track(now, result.demand, online, offline)
            except Exception:
                # Las features ya están publicadas: medir el error no debe tirar la corrida.
                log.exception("no se pudo medir el error de las predicciones")
    finally:
        flush()
    # Con al menos una región escrita la corrida sirve; las demás ya quedaron en el log.
    return 0 if result.written else 1


if __name__ == "__main__":
    sys.exit(main())
