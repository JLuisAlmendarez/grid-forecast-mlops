"""Etapa ``evaluate``: backtesting por meses, contra la regla ingenua y el pronóstico de la EIA."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from features.compute import HORIZON, PUBLICATION_LAG
from training.dataset import EIA_FORECAST, TARGET
from training.model import fit, load_params, predict

# La misma hora de hace una semana.
NAIVE = "demand_lag_168h"


def windows(
    dataset: pd.DataFrame, first_month: str, months: int
) -> Iterator[tuple[str, pd.DataFrame, pd.DataFrame]]:
    """Un mes de prueba a la vez, entrenando solo con lo que ya se conocía al empezarlo."""
    target = dataset["target_hour"]
    for start in pd.date_range(f"{first_month}-01", periods=months, freq="MS", tz="UTC"):
        end = start + pd.offsets.MonthBegin(1)
        # La primera predicción del mes se hizo 24 h antes, con demanda de 2 h antes de eso.
        known = start - HORIZON - PUBLICATION_LAG
        yield (
            f"{start:%Y-%m}",
            dataset[target <= known],
            dataset[(target >= start) & (target < end)],
        )


def backtest(
    dataset: pd.DataFrame, model_params: dict[str, Any], first_month: str, months: int
) -> pd.DataFrame:
    """Predicciones de todos los meses de prueba."""
    results: list[pd.DataFrame] = []
    for month, train, test in windows(dataset, first_month, months):
        if train.empty or test.empty:
            raise ValueError(f"no hay datos para probar {month}")
        results.append(test.assign(month=month, prediction=predict(fit(train, model_params), test)))
        print(f"{month}: {len(train)} filas de entrenamiento, {len(test)} de prueba")
    return pd.concat(results, ignore_index=True)


def summarize(results: pd.DataFrame) -> dict[str, float]:
    """MAPE (%) y MAE (MWh). Los tres se comparan en las mismas horas, donde hay dato de la EIA."""
    common = results.dropna(subset=[EIA_FORECAST])
    actual = common[TARGET].to_numpy(dtype=float)
    metrics: dict[str, float] = {"hours": len(common)}
    for name, column in (("model", "prediction"), ("naive", NAIVE), ("eia", EIA_FORECAST)):
        error = np.abs(common[column].to_numpy(dtype=float) - actual)
        metrics[f"mape_{name}"] = round(float((error / actual).mean() * 100), 3)
        metrics[f"mae_{name}"] = round(float(error.mean()), 1)
    metrics["improvement_over_naive"] = round(1 - metrics["mape_model"] / metrics["mape_naive"], 4)
    return metrics


def main() -> None:
    params = load_params()
    dataset = pd.read_parquet("data/training.parquet")
    results = backtest(dataset, params["model"], **params["backtest"])

    by_region = {str(code): summarize(group) for code, group in results.groupby("region")}
    metrics = {"regions": by_region, "overall": summarize(results)}
    Path("metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")

    rows = [
        {"month": key[0], "region": key[1], **summarize(group)}
        for key, group in results.groupby(["month", "region"])
    ]
    Path("reports").mkdir(exist_ok=True)
    pd.DataFrame(rows).to_csv("reports/backtest.csv", index=False)
    print(pd.DataFrame(by_region).T.to_string())


if __name__ == "__main__":
    main()
