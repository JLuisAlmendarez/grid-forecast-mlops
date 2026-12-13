import numpy as np
import pandas as pd
import pytest

from features.compute import FEATURE_COLUMNS, compute_features
from features.regions import REGIONS
from features.schema import DEMAND_HISTORY, FEATURES, TRAINING, problems
from training.dataset import build_region


@pytest.fixture
def features(demand, temperature) -> pd.DataFrame:
    temperature = temperature * 0 + 20.0
    issues = pd.DatetimeIndex(demand.index[300:310])
    return compute_features(demand, temperature, REGIONS["ERCO"], issues)


def test_computed_features_comply(features):
    assert set(FEATURES.columns) >= set(FEATURE_COLUMNS)
    assert problems(features, FEATURES) == []


def test_training_dataset_complies(demand, temperature):
    raw = pd.DataFrame({"demand_mwh": demand, "eia_forecast_mwh": np.nan})
    dataset = build_region(raw, temperature * 0 + 20.0, REGIONS["ERCO"]).reset_index()
    assert problems(dataset, TRAINING) == []


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("temp_fc_c", 293.1),  # kelvin
        ("demand_last", 0.0),
        ("demand_lag_48h", np.nan),
        ("region", "TEXAS"),
    ],
)
def test_bad_values_are_reported(features, column, value):
    features.iloc[2, features.columns.get_loc(column)] = value
    (found,) = problems(features, FEATURES)
    assert found.startswith(column)


def test_repeated_rows_missing_columns_and_leakage_are_reported(features):
    assert problems(pd.concat([features, features.iloc[:1]]), FEATURES)
    assert problems(features.drop(columns="temp_fc_c"), FEATURES)
    late = features.assign(data_hour=features["target_hour"] - pd.Timedelta(hours=24))
    assert any("data_hour" in found for found in problems(late, FEATURES))


def test_raw_history_may_have_gaps_but_not_repeated_hours(demand):
    history = pd.DataFrame(
        {"hour": demand.index, "region": "ERCO", "demand_mwh": 0.0, "eia_forecast_mwh": np.nan}
    )
    assert problems(history, DEMAND_HISTORY) == []
    assert problems(pd.concat([history, history.iloc[:1]]), DEMAND_HISTORY)
