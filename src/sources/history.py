"""Descarga la historia para entrenar: demanda, pronóstico de la EIA y temperatura."""

import argparse
import os
from pathlib import Path

import httpx
import pandas as pd

from features.regions import REGIONS
from sources.eia import EiaClient
from sources.open_meteo import OpenMeteoClient

# Primer día con pronósticos emitidos 2 días antes en las 5 ciudades.
DEFAULT_START = "2021-03-25"


def download(
    eia: EiaClient, weather: OpenMeteoClient, start: str, end: str, out: Path
) -> tuple[Path, Path]:
    first = pd.Timestamp(start, tz="UTC")
    last = pd.Timestamp(end, tz="UTC") + pd.Timedelta(hours=23)
    demand: list[pd.DataFrame] = []
    temperature: list[pd.DataFrame] = []
    for region in REGIONS.values():
        frame = pd.DataFrame(
            {
                "demand_mwh": eia.fetch(region.code, first, last, "D"),
                "eia_forecast_mwh": eia.fetch(region.code, first, last, "DF"),
            }
        )
        demand.append(_label(frame, region.code))
        temperature.append(_label(weather.previous_runs(region, start, end), region.code))
        print(f"{region.code}: {len(frame)} horas de demanda")

    out.mkdir(parents=True, exist_ok=True)
    paths = out / "eia_history.parquet", out / "temperature_history.parquet"
    pd.concat(demand, ignore_index=True).to_parquet(paths[0], index=False)
    pd.concat(temperature, ignore_index=True).to_parquet(paths[1], index=False)
    return paths


def _label(frame: pd.DataFrame, region: str) -> pd.DataFrame:
    return frame.rename_axis("hour").reset_index().assign(region=region)


def main() -> None:
    yesterday = (pd.Timestamp.now("UTC") - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--end", default=yesterday)
    parser.add_argument("--out", type=Path, default=Path("data"))
    args = parser.parse_args()
    with httpx.Client(timeout=120) as client:
        eia = EiaClient(client, os.environ["EIA_API_KEY"])
        for path in download(eia, OpenMeteoClient(client), args.start, args.end, args.out):
            print(path)


if __name__ == "__main__":
    main()
