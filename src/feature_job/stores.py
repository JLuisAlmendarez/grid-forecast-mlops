"""Almacén online (Redis) y offline (Parquet)."""

import math
from typing import Any, cast

import fsspec  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd
import redis

from features.compute import FEATURE_COLUMNS, FEATURE_VERSION

TTL_SECONDS = 4 * 3600
META_KEY = "features:meta"
BAD_RECORDS_KEY = "metrics:bad_records_total"


def region_key(code: str) -> str:
    return f"features:region:{code}"


def iso(moment: pd.Timestamp) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class OnlineStore:
    def __init__(self, client: redis.Redis) -> None:
        self._client = client

    def write_region(self, row: dict[str, Any], computed_at: pd.Timestamp) -> None:
        """Reemplaza el hash completo en una transacción: un lector nunca ve features mezcladas."""
        values = {name: float(row[name]) for name in FEATURE_COLUMNS}
        if not all(math.isfinite(v) for v in values.values()):
            raise ValueError("hay features sin valor")
        key = region_key(row["region"])
        mapping: dict[Any, Any] = {name: repr(value) for name, value in values.items()}
        mapping |= {
            "target_hour": iso(row["target_hour"]),
            "data_hour": iso(row["data_hour"]),
            "computed_at": iso(computed_at),
            "feature_version": FEATURE_VERSION,
        }
        with self._client.pipeline() as pipe:  # pyright: ignore[reportUnknownMemberType]
            pipe.delete(key)
            pipe.hset(key, mapping=mapping)
            pipe.expire(key, TTL_SECONDS)
            pipe.execute()

    def write_meta(self, run_at: pd.Timestamp, n_regions: int) -> None:
        self._client.hset(
            META_KEY,
            mapping={
                "last_run_at": iso(run_at),
                "feature_version": FEATURE_VERSION,
                "n_regions": str(n_regions),
            },
        )

    def count_bad_records(self, region: str, amount: int) -> None:
        """El pod muere al terminar, así que el contador vive en Redis y redis_exporter lo publica.

        Con amount=0 la serie existe desde antes del primer error; sin eso, Prometheus no ve el
        salto de "no existe" a 1 como un aumento.
        """
        self._client.hincrby(BAD_RECORDS_KEY, region, amount)


class OfflineStore:
    def __init__(self, uri: str, **storage_options: Any) -> None:
        # fsspec no publica tipos.
        fs, root = cast("tuple[Any, str]", fsspec.core.url_to_fs(uri, **storage_options))  # pyright: ignore[reportUnknownMemberType]
        self._fs = fs
        # En Azure las carpetas se crean solas, y hacerlo a mano pide permisos sobre toda la cuenta.
        self._needs_folders = "file" in fs.protocol
        self._root = root

    def write(self, features: pd.DataFrame, issue: pd.Timestamp) -> str:
        """Un archivo por hora de emisión: repetir una corrida lo sobrescribe, no lo duplica."""
        folder = f"{self._root}/features/date={issue:%Y-%m-%d}"
        path = f"{folder}/{issue:%H}.parquet"
        if self._needs_folders:
            self._fs.makedirs(folder, exist_ok=True)
        with self._fs.open(path, "wb") as file:
            features.reset_index().to_parquet(file, index=False)
        return path
