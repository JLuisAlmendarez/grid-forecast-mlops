"""Etapa ``train``: el modelo final, con toda la historia."""
# pyright: basic

from pathlib import Path

import joblib
import pandas as pd

from training.model import fit, load_params


def main() -> None:
    dataset = pd.read_parquet("data/training.parquet")
    model = fit(dataset, load_params()["model"])
    output = Path("models/model.joblib")
    output.parent.mkdir(exist_ok=True)
    joblib.dump(model, output)
    print(f"entrenado con {len(dataset)} filas, hasta {dataset['target_hour'].max()}")


if __name__ == "__main__":
    main()
