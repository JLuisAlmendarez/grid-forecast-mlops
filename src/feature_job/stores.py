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
# Lo que mide el job y publica la API en /metrics: cuando Prometheus lee, el pod del job ya no está.
DATA_HOUR_KEY = "metrics:data_hour"
ERROR_KEY = "metrics:prediction_abs_pct_error"
MAPE_24H_KEY = "metrics:prediction_mape_24h"
HOURS_24H_KEY = "metrics:prediction_hours_24h"
DRIFT_SHARE_KEY = "metrics:feature_drift_share"
DRIFT_SCORE_KEY = "metrics:feature_drift_score"  # campos "región:columna"

PREDICTION_COLUMNS = ["region", "target_hour", "demand_mwh", "model_version", "predicted_at"]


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
            # Sin TTL: si las features caducan, su antigüedad debe seguir creciendo.
            pipe.hset(DATA_HOUR_KEY, row["region"], iso(row["data_hour"]))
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

    def replace_metric(self, key: str, values: dict[str, float]) -> None:
        """Reemplaza el hash completo, para que una región sin dato no conserve el anterior."""
        with self._client.pipeline() as pipe:  # pyright: ignore[reportUnknownMemberType]
            pipe.delete(key)
            if values:
                mapping: dict[Any, Any] = {name: repr(value) for name, value in values.items()}
                pipe.hset(key, mapping=mapping)
            pipe.execute()

    def predictions(self, since: pd.Timestamp) -> pd.DataFrame:
        """Las predicciones que la API guardó desde ``since``."""
        rows: list[dict[str, str]] = []
        for key in self._client.scan_iter("pred:*"):  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            _, region, hour = _text(key).split(":", 2)
            saved = cast("dict[Any, Any]", self._client.hgetall(key))  # pyright: ignore[reportUnknownArgumentType]
            if saved:  # pudo caducar entre una llamada y la otra
                values = {_text(k): _text(v) for k, v in saved.items()}
                rows.append({"region": region, "target_hour": f"{hour}:00:00Z", **values})
        frame = pd.DataFrame(rows, columns=PREDICTION_COLUMNS).astype({"demand_mwh": float})
        for column in ("target_hour", "predicted_at"):
            frame[column] = pd.to_datetime(frame[column], utc=True).astype("datetime64[us, UTC]")
        return frame[frame["predicted_at"] >= since].reset_index(drop=True)


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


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
        path = self._hour_path("features", issue)
        self._write(features.reset_index(), path)
        return path

    def recent_features(self, now: pd.Timestamp, days: int) -> pd.DataFrame | None:
        """Las features publicadas en los últimos ``days`` días, o None si no hay."""
        frames = [
            self._read(path)
            for day in pd.date_range(end=now.floor("D"), periods=days + 1)
            for path in self._list(f"features/date={day:%Y-%m-%d}/*.parquet")
        ]
        return pd.concat(frames, ignore_index=True) if frames else None

    def write_predictions(self, predictions: pd.DataFrame) -> None:
        """Un archivo por hora pronosticada. Conserva las regiones que ya estaban en él."""
        for hour, group in predictions.groupby("target_hour"):
            path = self._hour_path("predictions", cast("pd.Timestamp", hour))
            saved = [self._read(path)] if self._fs.exists(path) else []
            merged = pd.concat([*saved, group], ignore_index=True)
            self._write(merged.drop_duplicates("region", keep="last"), path)

    def read_predictions(self, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        """Las predicciones hechas para las horas entre ``start`` y ``end``."""
        frames = [
            self._read(path)
            for day in pd.date_range(start.floor("D"), end.floor("D"))
            for path in self._list(f"predictions/date={day:%Y-%m-%d}/*.parquet")
        ]
        if not frames:
            return pd.DataFrame(columns=PREDICTION_COLUMNS)
        frame = pd.concat(frames, ignore_index=True)
        return frame[frame["target_hour"].between(start, end)].reset_index(drop=True)

    def write_text(self, name: str, content: str) -> str:
        path = f"{self._root}/{name}"
        self._make_folder(path)
        with self._fs.open(path, "wb") as file:
            file.write(content.encode())
        return path

    def _hour_path(self, kind: str, hour: pd.Timestamp) -> str:
        return f"{self._root}/{kind}/date={hour:%Y-%m-%d}/{hour:%H}.parquet"

    def _list(self, pattern: str) -> list[str]:
        return sorted(self._fs.glob(f"{self._root}/{pattern}"))

    def _read(self, path: str) -> pd.DataFrame:
        with self._fs.open(path, "rb") as file:
            return pd.read_parquet(file)

    def _write(self, frame: pd.DataFrame, path: str) -> None:
        self._make_folder(path)
        with self._fs.open(path, "wb") as file:
            frame.to_parquet(file, index=False)

    def _make_folder(self, path: str) -> None:
        if self._needs_folders:
            self._fs.makedirs(path.rsplit("/", 1)[0], exist_ok=True)
