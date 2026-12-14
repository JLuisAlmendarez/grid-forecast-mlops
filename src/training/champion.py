"""Descarga del registro el modelo champion y su referencia de drift, para las imágenes."""
# pyright: basic

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

import onnx
from mlflow import MlflowClient
from mlflow.store.artifact.artifact_repository_registry import get_artifact_repository

from features.regions import REGIONS
from training.register import REFERENCE_ARTIFACT, champion


def stamp(content: bytes, version: str, backtest_mape: dict[str, float]) -> bytes:
    """La versión solo se conoce después de registrar, por eso no viene desde el export."""
    proto = onnx.load_model_from_string(content)
    metadata = {"model_version": version, "backtest_mape": json.dumps(backtest_mape)}
    for key, value in metadata.items():
        entry = proto.metadata_props.add()
        entry.key, entry.value = key, value
    return proto.SerializeToString()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="donde quedan champion.onnx y reference.parquet")
    folder: Path = parser.parse_args().folder

    client = MlflowClient()
    current = champion(client)
    if current is None:
        raise SystemExit("no hay un modelo champion registrado")
    run = client.get_run(current.run_id)
    artifacts = get_artifact_repository(run.info.artifact_uri or "")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        content = Path(artifacts.download_artifacts("model/model.onnx", temporary)).read_bytes()
        if hashlib.md5(content).hexdigest() != current.tags["model_md5"]:
            raise SystemExit("el modelo descargado no es el que se registró")
        reference = Path(artifacts.download_artifacts(REFERENCE_ARTIFACT, temporary)).read_bytes()

    version = f"v{current.version}"
    backtest_mape = {code: run.data.metrics[f"{code}_mape_model"] for code in REGIONS}
    (folder / "champion.onnx").write_bytes(stamp(content, version, backtest_mape))
    (folder / "reference.parquet").write_bytes(reference)
    print(f"champion {version} en {folder}")
    if github_output := os.environ.get("GITHUB_OUTPUT"):
        with open(github_output, "a") as file:
            file.write(f"version={version}\n")


if __name__ == "__main__":
    main()
