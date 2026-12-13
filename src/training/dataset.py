"""Etapa ``features``: de la historia cruda al dataset de entrenamiento."""

from pathlib import Path

import pandas as pd
from pandera.pandas import DataFrameSchema

from features.compute import FEATURE_COLUMNS, compute_features
from features.quality import clean_history
from features.regions import REGIONS, Region
from features.schema import DEMAND_HISTORY, TEMPERATURE_HISTORY, TRAINING, problems

TARGET = "demand_mwh"
EIA_FORECAST = "eia_forecast_mwh"


def build_region(demand: pd.DataFrame, temperature: pd.DataFrame, region: Region) -> pd.DataFrame:
    """Filas con features y objetivo completos. Las que dependen de un hueco se descartan."""
    hours = pd.date_range(demand.index.min(), demand.index.max(), freq="h")
    clean = clean_history(demand["demand_mwh"].reindex(hours))
    official = clean_history(demand["eia_forecast_mwh"].reindex(hours))
    frame = compute_features(clean, temperature, region, pd.DatetimeIndex(hours))
    targets = pd.DatetimeIndex(frame["target_hour"])
    frame[TARGET] = clean.reindex(targets).to_numpy()
    frame[EIA_FORECAST] = official.reindex(targets).to_numpy()
    return frame.dropna(subset=[*FEATURE_COLUMNS, TARGET])


def build(demand: pd.DataFrame, temperature: pd.DataFrame) -> pd.DataFrame:
    frames = [
        build_region(_region(demand, code), _region(temperature, code), region)
        for code, region in REGIONS.items()
    ]
    return pd.concat(frames).reset_index().sort_values(["target_hour", "region"], ignore_index=True)


def prefer_served(dataset: pd.DataFrame, served: pd.DataFrame) -> pd.DataFrame:
    """Cambia las features recalculadas por las que de verdad se publicaron a esa hora.

    La EIA corrige la demanda después de publicarla: recalcular con la historia usa valores que no
    existían al predecir. Lo servido no tiene ese problema.
    """
    if served.empty:
        return dataset
    keys = ["region", "target_hour"]
    columns = ["issue_time", "data_hour", *FEATURE_COLUMNS]
    left = dataset.set_index(keys)
    right = served.drop_duplicates(keys, keep="last").set_index(keys)
    common = left.index.intersection(right.index)
    for column in columns:
        values = right.loc[common, column].astype(left[column].dtype)
        left.loc[common, column] = values
    return left.reset_index()[dataset.columns]


def _region(frame: pd.DataFrame, code: str) -> pd.DataFrame:
    return frame[frame["region"] == code].set_index("hour").drop(columns="region").sort_index()


def require(frame: pd.DataFrame, schema: DataFrameSchema, name: str) -> None:
    found = problems(frame, schema)
    if found:
        detail = "\n".join(found[:20])
        raise SystemExit(f"{name} no cumple su esquema ({len(found)} problemas):\n{detail}")


def main() -> None:
    data = Path("data")
    demand = pd.read_parquet(data / "eia_history.parquet")
    temperature = pd.read_parquet(data / "temperature_history.parquet")
    require(demand, DEMAND_HISTORY, "eia_history")
    require(temperature, TEMPERATURE_HISTORY, "temperature_history")
    dataset = prefer_served(
        build(demand, temperature), pd.read_parquet(data / "offline_features.parquet")
    )
    require(dataset, TRAINING, "training")
    dataset.to_parquet(data / "training.parquet", index=False)
    print(dataset.groupby("region")["target_hour"].agg(["count", "min", "max"]))


if __name__ == "__main__":
    main()
