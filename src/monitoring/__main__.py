"""Entrypoint del CronJob diario de drift. Se configura con variables de entorno."""

import logging
import os
import sys
from pathlib import Path
from typing import cast

import pandas as pd
import redis

from feature_job.__main__ import storage_options
from feature_job.stores import DRIFT_SCORE_KEY, DRIFT_SHARE_KEY, OfflineStore, OnlineStore
from features.schema import FEATURES, problems
from monitoring.drift import COLUMNS, PREDICTION, compare, same_weeks_last_year
from telemetry import configure

log = logging.getLogger(__name__)

HOURS = 24
# El clúster no está encendido siempre: las últimas 24 horas servidas pueden venir de varios días.
LOOK_BACK_DAYS = 7
MIN_HOURS = 12
MIN_REFERENCE_HOURS = 300


def run(
    now: pd.Timestamp, reference: pd.DataFrame, online: OnlineStore, offline: OfflineStore
) -> dict[str, float]:
    """Publica el drift de cada región y guarda su reporte. Devuelve la parte con drift."""
    served = offline.recent_features(now, LOOK_BACK_DAYS)
    if served is None:
        log.warning("no hay features publicadas en los últimos %d días", LOOK_BACK_DAYS)
        return {}
    predictions = offline.read_predictions(
        served["target_hour"].min(), served["target_hour"].max()
    )[["region", "target_hour", "demand_mwh"]].rename(columns={"demand_mwh": PREDICTION})

    shares: dict[str, float] = {}
    scores: dict[str, float] = {}
    for key, group in served.groupby("region"):
        region = str(key)
        current = group.sort_values("issue_time").tail(HOURS)
        current = current.merge(
            predictions.astype({"target_hour": current["target_hour"].dtype}),
            on=["region", "target_hour"],
            how="left",
        )
        last = cast("pd.Timestamp", current["target_hour"].max())
        past = same_weeks_last_year(reference, region, last)
        if len(current) < MIN_HOURS or len(past) < MIN_REFERENCE_HOURS:
            log.warning(
                "no hay datos suficientes para medir el drift",
                extra={"region": region, "hours": len(current), "reference_hours": len(past)},
            )
            continue
        if current[PREDICTION].notna().sum() < MIN_HOURS:
            current = current.drop(columns=PREDICTION)
        invalid = problems(current[list(FEATURES.columns)], FEATURES)
        drift = compare(current, past)
        shares[region] = drift.share
        scores |= {f"{region}:{column}": score for column, score in drift.scores.items()}
        path = offline.write_text(f"drift/date={now:%Y-%m-%d}/{region}.html", drift.html)
        log.info(
            "drift medido",
            extra={
                "region": region,
                "share": round(drift.share, 2),
                "missing": int(current[list(COLUMNS)].isna().sum().sum()),
                "out_of_range": len(invalid),
                "report": path,
            },
        )
    online.replace_metric(DRIFT_SHARE_KEY, shares)
    online.replace_metric(DRIFT_SCORE_KEY, scores)
    return shares


def main() -> int:
    flush = configure("drift")
    uri = os.environ["OFFLINE_URI"]
    try:
        with redis.Redis.from_url(os.environ["REDIS_URL"]) as client:  # pyright: ignore[reportUnknownMemberType]
            run(
                pd.Timestamp.now("UTC"),
                pd.read_parquet(Path(os.environ["REFERENCE_PATH"])),
                OnlineStore(client),
                OfflineStore(uri, **storage_options(uri)),
            )
    finally:
        flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
