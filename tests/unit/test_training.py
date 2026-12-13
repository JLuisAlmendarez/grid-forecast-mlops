import numpy as np
import pandas as pd
import pytest

from features.compute import HORIZON, PUBLICATION_LAG
from features.matrix import MODEL_COLUMNS, SCALE, model_matrix
from features.regions import REGIONS
from training.dataset import build_region, prefer_served
from training.evaluate import summarize, windows
from training.export import check_metrics, check_plausible, convert, max_relative_difference
from training.model import fit, predict
from training.offline import read_features

PARAMS = {"max_iter": 20, "random_state": 0}


@pytest.fixture
def dataset(demand, temperature) -> pd.DataFrame:
    # Un ciclo diario, en vez de la rampa, para que haya algo que aprender.
    daily = 1000 + 200 * np.sin(np.asarray(demand.index.hour) / 24 * 2 * np.pi)
    raw = pd.DataFrame({"demand_mwh": daily, "eia_forecast_mwh": daily}, index=demand.index)
    return build_region(raw, temperature, REGIONS["ERCO"]).reset_index()


def test_dataset_drops_rows_that_depend_on_a_gap(demand, temperature):
    raw = pd.DataFrame({"demand_mwh": 1000.0, "eia_forecast_mwh": 1000.0}, index=demand.index)
    complete = build_region(raw, temperature, REGIONS["ERCO"])
    gap = demand.index[500]
    raw.loc[gap, "demand_mwh"] = 0.0
    rows = build_region(raw, temperature, REGIONS["ERCO"])
    assert len(rows) < len(complete)
    assert gap not in set(rows["target_hour"])


def test_matrix_does_not_depend_on_the_size_of_the_region(dataset):
    bigger = dataset.copy()
    demand_columns = [c for c in dataset if c.startswith("demand_")]
    bigger[demand_columns] *= 10
    level = MODEL_COLUMNS.index(SCALE)
    small, big = model_matrix(dataset), model_matrix(bigger)
    assert small.shape == (len(dataset), len(MODEL_COLUMNS))
    np.testing.assert_allclose(
        np.delete(small, level, axis=1), np.delete(big, level, axis=1), rtol=1e-6
    )


def test_windows_train_only_with_what_was_known(dataset):
    (month, train, test), *rest = windows(dataset, "2026-07", 1)
    assert (month, rest) == ("2026-07", [])
    assert set(test["target_hour"].dt.month) == {7}
    first_issue = test["target_hour"].min() - HORIZON
    assert train["target_hour"].max() <= first_issue - PUBLICATION_LAG


def test_same_seed_gives_the_same_predictions(dataset):
    first, second = (predict(fit(dataset, PARAMS), dataset) for _ in range(2))
    np.testing.assert_array_equal(first, second)


def test_onnx_matches_scikit_learn(dataset):
    model = fit(dataset, PARAMS)
    onnx = convert(model, "2026-07-01")
    assert max_relative_difference(model, onnx, model_matrix(dataset)) < 1e-3


def test_summary_compares_the_three_on_the_same_hours():
    results = pd.DataFrame(
        {
            "demand_mwh": [100.0, 200.0, 100.0],
            "prediction": [110.0, 200.0, 900.0],
            "demand_lag_168h": [120.0, 200.0, 900.0],
            "eia_forecast_mwh": [105.0, 200.0, np.nan],
        }
    )
    metrics = summarize(results)
    assert metrics["hours"] == 2
    assert (metrics["mape_model"], metrics["mape_naive"], metrics["mape_eia"]) == (5, 10, 2.5)
    assert metrics["improvement_over_naive"] == 0.5


def test_export_stops_if_any_region_is_not_good_enough():
    regions = {"ERCO": {"improvement_over_naive": 0.6}, "PJM": {"improvement_over_naive": 0.1}}
    with pytest.raises(SystemExit, match="PJM"):
        check_metrics({"regions": regions}, 0.2)
    check_metrics({"regions": regions}, 0.05)


def test_export_stops_on_implausible_predictions():
    results = pd.DataFrame(
        {"region": "ERCO", "demand_mwh": [100.0, 200.0], "prediction": [110.0, 190.0]}
    )
    check_plausible(results)
    with pytest.raises(SystemExit, match="ERCO"):
        check_plausible(results.assign(prediction=[110.0, 900.0]))


def test_served_features_replace_the_recomputed_ones(dataset, tmp_path):
    served = dataset.iloc[[5, 6]].drop(columns=["demand_mwh", "eia_forecast_mwh"])
    served = served.assign(demand_last=7.0, feature_version=["1", "0"])  # la segunda es vieja
    for day, rows in (("2026-06-20", served), ("2026-07-30", served.assign(demand_last=8.0))):
        folder = tmp_path / f"features/date={day}"
        folder.mkdir(parents=True)
        rows.to_parquet(folder / "00.parquet", index=False)

    read = read_features(str(tmp_path), "2026-07-01")  # la del 30 de julio queda fuera
    assert len(read) == 1
    merged = prefer_served(dataset, read)
    assert merged["demand_last"].iloc[5] == 7.0
    pd.testing.assert_frame_equal(merged.drop(index=5), dataset.drop(index=5))
    assert prefer_served(dataset, read.iloc[:0]) is dataset
