"""Descarga del registro el modelo champion y le escribe su versión, para la imagen de la API."""
# pyright: basic

import argparse
import hashlib
import os
import tempfile
from pathlib import Path

import onnx
from mlflow import MlflowClient
from mlflow.store.artifact.artifact_repository_registry import get_artifact_repository

from training.register import champion


def stamp(content: bytes, version: str) -> bytes:
    """La versión solo se conoce después de registrar, por eso no viene desde el export."""
    proto = onnx.load_model_from_string(content)
    entry = proto.metadata_props.add()
    entry.key, entry.value = "model_version", version
    return proto.SerializeToString()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output: Path = parser.parse_args().output

    client = MlflowClient()
    current = champion(client)
    if current is None:
        raise SystemExit("no hay un modelo champion registrado")
    with tempfile.TemporaryDirectory() as folder:
        uri = client.get_run(current.run_id).info.artifact_uri or ""
        content = Path(
            get_artifact_repository(uri).download_artifacts("model/model.onnx", folder)
        ).read_bytes()
    if hashlib.md5(content).hexdigest() != current.tags["model_md5"]:
        raise SystemExit("el modelo descargado no es el que se registró")

    version = f"v{current.version}"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(stamp(content, version))
    print(f"champion {version} en {output}")
    if github_output := os.environ.get("GITHUB_OUTPUT"):
        with open(github_output, "a") as file:
            file.write(f"version={version}\n")


if __name__ == "__main__":
    main()
