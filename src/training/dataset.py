"""Etapa ``features``: de la historia cruda al dataset de entrenamiento."""

from pathlib import Path

import pandas as pd

from features.compute import FEATURE_COLUMNS, compute_features
from features.quality import clean_history
from features.regions import REGIONS, Region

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


def _region(frame: pd.DataFrame, code: str) -> pd.DataFrame:
    return frame[frame["region"] == code].set_index("hour").drop(columns="region").sort_index()


def main() -> None:
    data = Path("data")
    dataset = build(
        pd.read_parquet(data / "eia_history.parquet"),
        pd.read_parquet(data / "temperature_history.parquet"),
    )
    dataset.to_parquet(data / "training.parquet", index=False)
    print(dataset.groupby("region")["target_hour"].agg(["count", "min", "max"]))


if __name__ == "__main__":
    main()
