"""Entrypoint del CronJob. Se configura con variables de entorno."""

import json
import logging
import os
import sys
from typing import Any

import httpx
import pandas as pd
import redis

from feature_job.job import run
from feature_job.stores import OfflineStore, OnlineStore
from features.regions import REGIONS
from sources.eia import EiaClient
from sources.open_meteo import OpenMeteoClient

_STANDARD_FIELDS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": pd.Timestamp(record.created, unit="s", tz="UTC").isoformat(),
            "level": record.levelname,
            "message": record.getMessage(),
        }
        entry |= {k: v for k, v in vars(record).items() if k not in _STANDARD_FIELDS}
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def main() -> int:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    for noisy in ("httpx", "azure"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    offline_uri = os.environ["OFFLINE_URI"]
    # En Azure entra con Workload Identity: anon=False hace que adlfs use DefaultAzureCredential.
    options: dict[str, Any] = (
        {"account_name": os.environ["AZURE_STORAGE_ACCOUNT"], "anon": False}
        if offline_uri.startswith("abfs")
        else {}
    )
    with (
        httpx.Client(timeout=30) as http,
        redis.Redis.from_url(os.environ["REDIS_URL"]) as client,  # pyright: ignore[reportUnknownMemberType],
    ):
        written = run(
            pd.Timestamp.now("UTC"),
            REGIONS.values(),
            EiaClient(http, os.environ["EIA_API_KEY"]),
            OpenMeteoClient(http),
            OnlineStore(client),
            OfflineStore(offline_uri, **options),
        )
    # Con al menos una región escrita la corrida sirve; las demás ya quedaron en el log.
    return 0 if written else 1


if __name__ == "__main__":
    sys.exit(main())
