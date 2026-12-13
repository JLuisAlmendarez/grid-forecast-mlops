import numpy as np
import pandas as pd
import pytest

from features.quality import check_demand, clean_history

HOURS = pd.date_range("2026-06-01", periods=24, freq="h", tz="UTC")


@pytest.fixture
def flat() -> pd.Series:
    return pd.Series(1000.0, index=HOURS)


def test_clean_demand_has_no_problems(flat):
    assert check_demand(flat, HOURS) == []


@pytest.mark.parametrize(
    ("value", "kinds"),
    [
        (np.nan, ["missing"]),
        (0.0, ["non_positive"]),
        (-5.0, ["non_positive"]),
        (5000.0, ["jump", "jump"]),  # al subir y al volver
    ],
)
def test_detects_bad_values(flat, value, kinds):
    flat.iloc[5] = value
    assert [p.kind for p in check_demand(flat, HOURS)] == kinds


def test_detects_absent_hours(flat):
    problems = check_demand(flat.drop(HOURS[3]), HOURS)
    assert [(p.kind, p.hour) for p in problems] == [("missing", HOURS[3])]


def test_ignores_hours_the_features_do_not_use(flat):
    flat.iloc[5] = -1
    assert check_demand(flat, HOURS[10:]) == []


def test_clean_history_drops_impossible_values_and_keeps_real_ramps():
    demand = pd.Series(1000.0, index=HOURS)
    demand.iloc[3] = 0.0
    demand.iloc[8] = 2_147_480_000.0  # desborde real de PJM
    demand.iloc[12] = 1800.0  # pico aislado
    demand.iloc[16:] = 1290.0  # un cambio de nivel que se mantiene es real
    cleaned = clean_history(demand)
    assert cleaned.index[cleaned.isna()].tolist() == [HOURS[3], HOURS[8], HOURS[12]]
