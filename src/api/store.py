"""Lo que la API lee y escribe en Redis."""

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

import redis

from feature_job.stores import (
    DATA_HOUR_KEY,
    DRIFT_SCORE_KEY,
    DRIFT_SHARE_KEY,
    ERROR_KEY,
    HOURS_24H_KEY,
    MAPE_24H_KEY,
    region_key,
)
from features.compute import FEATURE_COLUMNS, FEATURE_VERSION

# La hora pronosticada está 24 h adelante, así que quedan otras 24 para compararla con la real.
PREDICTION_TTL_SECONDS = 48 * 3600
RATE_WINDOW_SECONDS = 60


class FeaturesUnavailableError(Exception):
    """No hay features que se puedan usar para esta región."""


@dataclass(frozen=True)
class RegionFeatures:
    values: dict[str, float]
    target_hour: datetime
    data_hour: datetime
    computed_at: datetime


@dataclass(frozen=True)
class Monitoring:
    """Lo que midieron el feature-job y el job de drift."""

    data_hours: dict[str, datetime]
    error: dict[str, float]
    mape_24h: dict[str, float]
    hours_24h: dict[str, float]
    drift_share: dict[str, float]
    drift_score: dict[tuple[str, str], float]


class Store:
    def __init__(self, client: redis.Redis) -> None:
        self._client = client

    def ping(self) -> bool:
        try:
            return bool(self._client.ping())  # pyright: ignore[reportUnknownMemberType]
        except redis.RedisError:
            return False

    def features(self, region: str) -> RegionFeatures:
        raw = cast("dict[bytes, bytes]", self._client.hgetall(region_key(region)))
        row = {key.decode(): value.decode() for key, value in raw.items()}
        if not row:
            # Caducan a las 4 h: el job no corre o rechazó los datos de la región.
            raise FeaturesUnavailableError("no hay features vigentes")
        if row.get("feature_version") != FEATURE_VERSION:
            raise FeaturesUnavailableError(
                f"las features son de la versión {row.get('feature_version')} "
                f"y la API espera la {FEATURE_VERSION}"
            )
        try:
            return RegionFeatures(
                values={name: float(row[name]) for name in FEATURE_COLUMNS},
                target_hour=datetime.fromisoformat(row["target_hour"]),
                data_hour=datetime.fromisoformat(row["data_hour"]),
                computed_at=datetime.fromisoformat(row["computed_at"]),
            )
        except (KeyError, ValueError) as error:
            raise FeaturesUnavailableError("las features están incompletas") from error

    def monitoring(self) -> Monitoring:
        keys = (
            DATA_HOUR_KEY,
            ERROR_KEY,
            MAPE_24H_KEY,
            HOURS_24H_KEY,
            DRIFT_SHARE_KEY,
            DRIFT_SCORE_KEY,
        )
        with self._client.pipeline(transaction=False) as pipe:  # pyright: ignore[reportUnknownMemberType]
            for key in keys:
                pipe.hgetall(key)
            raw = cast("list[dict[bytes, bytes]]", pipe.execute())
        hours, *numbers, scores = [{k.decode(): v.decode() for k, v in h.items()} for h in raw]
        error, mape_24h, hours_24h, drift_share = (
            {region: float(value) for region, value in number.items()} for number in numbers
        )
        return Monitoring(
            data_hours={region: datetime.fromisoformat(hour) for region, hour in hours.items()},
            error=error,
            mape_24h=mape_24h,
            hours_24h=hours_24h,
            drift_share=drift_share,
            drift_score={
                (field.partition(":")[0], field.partition(":")[2]): float(value)
                for field, value in scores.items()
            },
        )

    def save_prediction(
        self, region: str, target_hour: datetime, demand_mwh: float, model_version: str
    ) -> None:
        """Para calcular el error cuando se publique la demanda real. La última predicción gana."""
        key = f"pred:{region}:{target_hour:%Y-%m-%dT%H}"
        mapping: dict[Any, Any] = {
            "demand_mwh": repr(demand_mwh),
            "model_version": model_version,
            "predicted_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        with self._client.pipeline() as pipe:  # pyright: ignore[reportUnknownMemberType]
            pipe.hset(key, mapping=mapping)
            pipe.expire(key, PREDICTION_TTL_SECONDS)
            pipe.execute()

    def count_request(self, client_ip: str) -> int:
        """Requests de esta IP en el minuto actual, contando este. Vale para todas las réplicas."""
        key = f"rate:{client_ip}:{int(time.time()) // RATE_WINDOW_SECONDS}"
        with self._client.pipeline() as pipe:  # pyright: ignore[reportUnknownMemberType]
            pipe.incr(key)
            pipe.expire(key, RATE_WINDOW_SECONDS)
            return int(pipe.execute()[0])
