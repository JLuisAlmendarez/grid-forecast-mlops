"""Etapa ``offline``: baja las features que publicó el feature-job, para entrenar con lo servido."""

import os
from typing import Any, cast

import fsspec  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd

from features.compute import FEATURE_COLUMNS, FEATURE_VERSION
from training.model import load_params

OUTPUT = "data/offline_features.parquet"
KEYS = ["issue_time", "region", "target_hour", "data_hour"]


def read_features(uri: str, end: str, **storage_options: Any) -> pd.DataFrame:
    """Las horas emitidas hasta el día ``end``, solo de la versión actual de las features."""
    fs, root = cast("tuple[Any, str]", fsspec.core.url_to_fs(uri, **storage_options))  # pyright: ignore[reportUnknownMemberType]
    files = [
        path
        for path in sorted(fs.glob(f"{root}/features/date=*/*.parquet"))
        if path.split("date=")[1][:10] <= end
    ]
    frames: list[pd.DataFrame] = []
    for path in files:
        with fs.open(path, "rb") as file:
            frames.append(pd.read_parquet(file))
    columns = [*KEYS, *FEATURE_COLUMNS]
    if not frames:
        return pd.DataFrame(columns=columns)
    frame = pd.concat(frames, ignore_index=True)
    return frame.loc[frame["feature_version"] == FEATURE_VERSION, columns].reset_index(drop=True)


def main() -> None:
    features = read_features(
        "abfs://offline",
        load_params()["history"]["end"],
        account_name=os.environ.get("AZURE_STORAGE_ACCOUNT", "stgridforecastdevwcus"),
        anon=False,
    )
    features.to_parquet(OUTPUT, index=False)
    print(f"{len(features)} filas publicadas por el feature-job")


if __name__ == "__main__":
    main()
