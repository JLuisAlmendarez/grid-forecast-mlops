import numpy as np
import pandas as pd
import pytest

from features.compute import FEATURE_COLUMNS
from features.matrix import MODEL_COLUMNS
from training.dataset import EIA_FORECAST, TARGET
from training.model import load_params
from training.search import TEMPERATURES, candidates, predict_month, validate, validation_start


@pytest.fixture(scope="module")
def dataset() -> pd.DataFrame:
    """Dos regiones con una curva diaria, durante cinco meses."""
    hours = pd.date_range("2025-01-01", "2025-06-01", freq="h", tz="UTC", inclusive="left")
    frames = []
    for region, level in (("ERCO", 50_000.0), ("PJM", 90_000.0)):
        frame = pd.DataFrame({name: level for name in FEATURE_COLUMNS}, index=range(len(hours)))
        frame["hour"], frame["weekday"] = hours.hour, hours.weekday
        frame[TARGET] = level * (1 + 0.2 * np.sin(hours.hour / 24 * 2 * np.pi))
        frames.append(frame.assign(region=region, target_hour=hours, **{EIA_FORECAST: level}))
    return pd.concat(frames, ignore_index=True)


def small(name):
    current = {**load_params()["model"], "max_iter": 30, "min_samples_leaf": 5}
    return next(c for c in candidates(current) if c.name == name)


def test_validation_ends_where_the_backtest_starts():
    assert validation_start("2025-12", 12) == "2024-12"


def test_names_are_unique_and_include_the_current_model():
    current = load_params()["model"]
    found = {c.name: c for c in candidates(current)}
    assert len(found) == len(candidates(current))
    assert found["actual"].params == current


def test_removed_columns_are_not_seen(dataset):
    seen = []

    class Spy:
        def fit(self, matrix, _ratio):
            seen.append(matrix.shape[1])
            return self

        def predict(self, matrix):
            return np.ones(len(matrix))

    candidate = small("sin-temperatura")
    predict_month(type(candidate)("x", "x", Spy, without=candidate.without), dataset, dataset[:5])
    assert seen == [len(MODEL_COLUMNS) - len(TEMPERATURES)]
    assert len(TEMPERATURES) == 3


@pytest.mark.parametrize("name", ["actual", "lineal", "uno-por-region"])
def test_metrics_of_each_kind_of_model(dataset, name):
    rows = validate(small(name), dataset, "2025-04", 2)
    values = {key: value for key, value, _ in rows}
    assert values["mape"] < 5
    assert {"ERCO_mape", "PJM_mape", "worst_region_mape"} <= set(values)
    assert [step for key, _, step in rows if key == "monthly_mape"] == [0, 1]
