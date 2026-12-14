"""Una corrida del feature-job.

Cada corrida descarga los 8 días que necesitan las features, así que también sirve de backfill al
levantar un clúster vacío: no depende de lo que haya en Redis.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import pandas as pd
from opentelemetry import trace

from feature_job.stores import OfflineStore, OnlineStore
from features.compute import FEATURE_VERSION, PUBLICATION_LAG, compute_features, required_hours
from features.quality import check_demand
from features.regions import Region
from features.schema import FEATURES
from features.schema import problems as schema_problems
from sources.http import SourceError

log = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

HISTORY = pd.Timedelta(days=8)
# Antigüedad máxima de la última hora de demanda. Más vieja que esto, no se publica.
MAX_DATA_AGE = pd.Timedelta(hours=4)


class DemandSource(Protocol):
    def fetch(self, region: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.Series: ...


class WeatherSource(Protocol):
    def forecast(self, region: Region) -> pd.DataFrame: ...


class RejectedError(Exception):
    """Los datos de una región no pasan la revisión de calidad."""

    def __init__(self, reason: str, bad_records: int) -> None:
        super().__init__(reason)
        self.bad_records = bad_records


@dataclass
class RunResult:
    written: list[str] = field(default_factory=list[str])
    # La demanda descargada, para calcular el error de las predicciones de ayer.
    demand: dict[str, pd.Series] = field(default_factory=dict[str, pd.Series])


def run(
    now: pd.Timestamp,
    regions: Iterable[Region],
    demand_source: DemandSource,
    weather_source: WeatherSource,
    online: OnlineStore,
    offline: OfflineStore,
) -> RunResult:
    """Publica las features de cada región.

    Una región con datos malos o sin respuesta no se escribe y no detiene a las demás: sus features
    anteriores caducan por TTL.
    """
    issue = now.floor("h")
    frames: list[pd.DataFrame] = []
    result = RunResult()
    for region in regions:
        online.count_bad_records(region.code, 0)
        try:
            with tracer.start_as_current_span("región", attributes={"region": region.code}):
                demand = demand_source.fetch(region.code, issue - HISTORY, issue)
                result.demand[region.code] = demand
                frame = _build(issue, region, demand, weather_source)
        except RejectedError as error:
            online.count_bad_records(region.code, error.bad_records)
            log.error("región rechazada", extra={"region": region.code, "reason": str(error)})
            continue
        except SourceError as error:
            log.error("fuente no disponible", extra={"region": region.code, "reason": str(error)})
            continue
        row = cast("dict[str, Any]", frame.iloc[0].to_dict())
        online.write_region(row, computed_at=now)
        frames.append(frame)
        result.written.append(region.code)
        log.info(
            "features escritas",
            extra={"region": region.code, "data_hour": row["data_hour"].isoformat()},
        )

    if frames:
        online.write_meta(now, len(result.written))
        offline.write(
            pd.concat(frames).assign(computed_at=now, feature_version=FEATURE_VERSION), issue
        )
    return result


def _build(
    issue: pd.Timestamp, region: Region, demand: pd.Series, weather_source: WeatherSource
) -> pd.DataFrame:
    published = demand.loc[: issue - PUBLICATION_LAG].dropna()
    if published.empty:
        raise RejectedError("la EIA no devolvió demanda", 1)
    data_hour = published.index[-1]
    if issue - data_hour > MAX_DATA_AGE:
        raise RejectedError(f"la última hora publicada es {data_hour:%Y-%m-%dT%H}Z", 1)

    problems = check_demand(demand, required_hours(issue, data_hour))
    if problems:
        detail = "; ".join(f"{p.kind} {p.hour:%Y-%m-%dT%H}Z ({p.detail})" for p in problems[:5])
        raise RejectedError(detail, len(problems))

    frame = compute_features(
        demand,
        weather_source.forecast(region),
        region,
        pd.DatetimeIndex([issue]),
        pd.DatetimeIndex([data_hour]),
    )
    if bool(frame.isna().any(axis=None)):
        raise RejectedError("el pronóstico de temperatura está incompleto", 1)
    invalid = schema_problems(frame, FEATURES)
    if invalid:
        raise RejectedError("; ".join(invalid[:5]), len(invalid))
    return frame
