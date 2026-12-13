import numpy as np
import pandas as pd
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from features.compute import (
    FEATURE_COLUMNS,
    HORIZON,
    PUBLICATION_LAG,
    TEMP_LEAD_1D,
    TEMP_LEAD_2D,
    compute_features,
    required_hours,
)
from features.regions import REGIONS

ERCO = REGIONS["ERCO"]
ISSUE = pd.Timestamp("2026-06-20T16:00Z")


def one(demand, temperature, issue=ISSUE, region=ERCO, **kwargs) -> pd.Series:
    return compute_features(demand, temperature, region, pd.DatetimeIndex([issue]), **kwargs).iloc[
        0
    ]


def test_demand_features_match_their_definition(demand, temperature):
    row = one(demand, temperature)
    target = ISSUE + pd.Timedelta(hours=24)
    last = demand[ISSUE - pd.Timedelta(hours=2)]

    assert row["target_hour"] == target
    assert row["data_hour"] == ISSUE - pd.Timedelta(hours=2)
    assert row["demand_lag_48h"] == demand[target - pd.Timedelta(hours=48)]
    assert row["demand_lag_168h"] == demand[target - pd.Timedelta(hours=168)]
    assert row["demand_same_hour_avg_7d"] == demand[target] - 108  # promedio de 48, 72, ..., 168
    assert row["demand_last"] == last
    assert row["demand_avg_24h"] == last - 11.5
    assert row["demand_max_24h"] == last


def test_day_extremes_use_the_forecast_that_existed_at_issue_time(demand, temperature):
    row = one(demand, temperature)
    # El objetivo es 2026-06-21 11:00 en Dallas; su día local va de 05:00Z a 04:00Z del 22.
    assert row["temp_fc_c"] == temperature.loc["2026-06-21T16:00Z", TEMP_LEAD_1D]
    assert row["temp_fc_min_day"] == temperature.loc["2026-06-21T05:00Z", TEMP_LEAD_1D]
    assert row["temp_fc_max_day"] == temperature.loc["2026-06-22T04:00Z", TEMP_LEAD_2D]


def test_calendar_is_local_to_the_region(demand, temperature):
    # 2026-07-05T02:00Z todavía es 4 de julio (sábado) en Dallas.
    row = one(demand, temperature, issue=pd.Timestamp("2026-07-04T02:00Z"))
    assert (row["hour"], row["weekday"], row["is_holiday"]) == (21, 5, 1)


@pytest.mark.parametrize("day", ["2026-03-08", "2026-11-01"])
def test_day_extremes_cover_the_whole_day_on_dst_changes(day):
    local = pd.date_range(
        day, pd.Timestamp(day) + pd.Timedelta(days=1), freq="h", tz=ERCO.timezone, inclusive="left"
    )
    hours = pd.date_range(
        local[0] - pd.Timedelta(days=12), local[-1] + pd.Timedelta(days=2), freq="h"
    ).tz_convert("UTC")
    temps = pd.Series(np.arange(len(hours), dtype=float), index=hours)
    frame = pd.DataFrame({TEMP_LEAD_1D: temps, TEMP_LEAD_2D: temps})
    demand = pd.Series(1.0, index=hours)
    for target in (local[0], local[-1]):
        row = one(demand, frame, issue=target.tz_convert("UTC") - HORIZON)
        assert row["temp_fc_min_day"] == temps[local[0]]
        assert row["temp_fc_max_day"] == temps[local[-1]]


def test_batch_and_single_rows_are_identical(demand, temperature):
    """Entrenar (muchas filas) y servir (una) deben dar lo mismo: evita training-serving skew."""
    issues = pd.date_range("2026-06-12", periods=200, freq="h", tz="UTC")
    batch = compute_features(demand, temperature, ERCO, issues)
    assert not batch.isna().any(axis=None)
    for issue in issues[::17]:
        single = compute_features(demand, temperature, ERCO, pd.DatetimeIndex([issue]))
        pd.testing.assert_frame_equal(single, batch.loc[[issue]], check_freq=False)


@settings(max_examples=40, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(offset=st.integers(0, 24 * 20), noise=st.floats(-1e6, 1e6))
def test_no_feature_uses_information_from_after_issue_time(demand, temperature, offset, noise):
    issue = pd.Timestamp("2026-06-12", tz="UTC") + pd.Timedelta(hours=offset)
    future_demand = demand.copy()
    future_demand[future_demand.index > issue - PUBLICATION_LAG] = noise
    future_temps = temperature.copy()
    index = future_temps.index
    # Un pronóstico con N días de antelación se emitió N días antes de su hora válida.
    future_temps.loc[index - pd.Timedelta(days=1) > issue, TEMP_LEAD_1D] = noise
    future_temps.loc[index - pd.Timedelta(days=2) > issue, TEMP_LEAD_2D] = noise

    expected = one(demand, temperature, issue=issue)
    actual = one(future_demand, future_temps, issue=issue)
    pd.testing.assert_series_equal(actual, expected)


def test_rejects_a_data_hour_that_was_not_published_yet(demand, temperature):
    with pytest.raises(ValueError, match="data_hour"):
        one(demand, temperature, data_hours=pd.DatetimeIndex([ISSUE - pd.Timedelta(hours=1)]))


def test_required_hours_are_exactly_the_ones_that_matter(demand, temperature):
    """Quitar una hora requerida deja un NaN; quitar todas las demás no cambia nada."""
    hours = required_hours(ISSUE, ISSUE - PUBLICATION_LAG)
    names = list(FEATURE_COLUMNS)
    pd.testing.assert_series_equal(
        one(demand.reindex(hours), temperature)[names], one(demand, temperature)[names]
    )
    for hour in hours:
        assert one(demand.drop(hour), temperature)[names].isna().any()
