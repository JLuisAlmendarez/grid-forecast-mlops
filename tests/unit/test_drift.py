"""El drift con Evidently sobre datos inventados."""

import numpy as np
import pandas as pd
import pytest

from feature_job.stores import DRIFT_SCORE_KEY, DRIFT_SHARE_KEY, OfflineStore
from features.compute import FEATURE_COLUMNS
from monitoring.__main__ import run
from monitoring.drift import COLUMNS, PREDICTION, compare, same_weeks_last_year

NOW = pd.Timestamp("2026-12-13T16:05:00Z")


def hourly(end, hours, seed=0):
    """Features de ERCO parecidas a las reales, una fila por hora."""
    noise = np.random.default_rng(seed).normal(size=(hours, len(FEATURE_COLUMNS)))
    frame = pd.DataFrame(noise, columns=list(FEATURE_COLUMNS))
    demand = [name for name in COLUMNS if name.startswith("demand_")]
    frame[demand] = 50_000 + 5_000 * frame[demand]
    frame[[name for name in COLUMNS if name.startswith("temp_")]] += 15
    frame["region"] = "ERCO"
    frame["target_hour"] = pd.date_range(end=end, periods=hours, freq="h")
    frame["data_hour"] = frame["target_hour"] - pd.Timedelta(hours=26)
    return frame


@pytest.fixture(scope="module")
def reference():
    frame = hourly(pd.Timestamp("2026-11-30T00:00Z"), 24 * 400)
    return frame[["region", "target_hour", *COLUMNS]].assign(**{PREDICTION: 50_000.0})


class Online:
    def __init__(self):
        self.metrics = {}

    def replace_metric(self, key, values):
        self.metrics[key] = values


def publish(tmp_path, frame):
    store = OfflineStore(str(tmp_path))
    for row in range(len(frame)):
        one = frame.iloc[[row]]
        issue = one["target_hour"].iloc[0] - pd.Timedelta(days=1)
        store.write(one.assign(issue_time=issue).set_index("region"), issue)
    return store


def test_reference_is_the_same_weeks_of_last_year(reference):
    target = pd.Timestamp("2026-12-14T16:00Z")
    hours = same_weeks_last_year(reference, "ERCO", target)["target_hour"]
    assert hours.min() == pd.Timestamp("2025-12-01T16:00Z")
    assert hours.max() == pd.Timestamp("2025-12-29T16:00Z")
    assert same_weeks_last_year(reference, "PJM", target).empty


def test_only_the_changed_column_drifts(reference):
    current = hourly(NOW.floor("h"), 24, seed=1)
    current["temp_fc_c"] += 273  # grados Kelvin por error
    result = compare(current, reference)
    assert [name for name, score in result.scores.items() if score > 1.5] == ["temp_fc_c"]
    assert result.share == pytest.approx(1 / len(COLUMNS))
    assert "<html" in result.html


def test_job_publishes_metrics_and_report(tmp_path, reference):
    frame = hourly(NOW.floor("h") + pd.Timedelta(days=1), 24, seed=1)
    frame[list(COLUMNS)] *= 3
    online = Online()
    shares = run(NOW, reference, online, publish(tmp_path, frame))
    assert shares["ERCO"] == 1.0
    assert online.metrics[DRIFT_SHARE_KEY] == shares
    assert set(online.metrics[DRIFT_SCORE_KEY]) == {f"ERCO:{name}" for name in COLUMNS}
    assert (tmp_path / "drift/date=2026-12-13/ERCO.html").stat().st_size > 1000


def test_too_few_hours_are_not_measured(tmp_path, reference):
    frame = hourly(NOW.floor("h") + pd.Timedelta(days=1), 5)
    assert run(NOW, reference, Online(), publish(tmp_path, frame)) == {}
    assert run(NOW, reference, Online(), OfflineStore(str(tmp_path / "vacío"))) == {}
