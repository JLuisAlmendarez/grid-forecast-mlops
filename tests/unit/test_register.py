"""El registro contra un cliente de MLflow falso. Contra Azure ML lo prueba model.yml."""

from types import SimpleNamespace

import pandas as pd
import pytest
import yaml
from mlflow.exceptions import MlflowException

from training.register import champion, output_hashes, plot_backtest, register, run_metrics

LOCK = """
stages:
  features: {outs: [{path: data/training.parquet, md5: datos}]}
  export: {outs: [{path: models/model.onnx, md5: modelo}]}
  sin_salidas: {}
"""


class Client:
    """Solo lo que se consulta; cualquier escritura falla porque no existe el método."""

    def __init__(self, tags=None, error=None):
        self.tags, self.error = tags, error

    def get_registered_model(self, name):
        if self.error:
            raise self.error
        return SimpleNamespace(tags=self.tags)

    def get_model_version(self, name, version):
        return SimpleNamespace(version=version, run_id="r1", tags={"model_md5": "modelo"})


def failure(code):
    error = MlflowException("falla")
    error.error_code = code
    return error


def test_hashes_come_from_every_stage():
    assert output_hashes(yaml.safe_load(LOCK)) == {
        "data/training.parquet": "datos",
        "models/model.onnx": "modelo",
    }


def test_unchanged_model_is_not_registered_again(tmp_path, monkeypatch):
    (tmp_path / "dvc.lock").write_text(LOCK)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("training.register.has_reference", lambda *_: True)
    assert register(Client({"champion": "7"}), "abc") == ("7", False)


def test_old_champion_without_reference_gets_one(tmp_path, monkeypatch):
    (tmp_path / "dvc.lock").write_text(LOCK)
    monkeypatch.chdir(tmp_path)
    saved = []
    monkeypatch.setattr(
        "training.register.log_reference", lambda _client, run, _folder: saved.append(run)
    )
    monkeypatch.setattr("training.register.has_reference", lambda *_: False)
    assert register(Client({"champion": "7"}), "abc") == ("7", False)
    assert saved == ["r1"]


def test_first_registration_has_no_champion():
    assert champion(Client(error=failure("RESOURCE_DOES_NOT_EXIST"))) is None


def test_other_errors_are_not_mistaken_for_a_missing_model():
    with pytest.raises(MlflowException):
        champion(Client(error=failure("PERMISSION_DENIED")))


def test_metrics_and_plot(tmp_path):
    rows = [
        {"month": m, "region": r, "mape_model": 3.0, "mape_naive": 8.0, "mape_eia": 4.0}
        for m in ("2025-12", "2026-01")
        for r in ("CISO", "ERCO", "MISO", "NYIS", "PJM")
    ]
    backtest = pd.DataFrame(rows)
    metrics = {"overall": {"mape_model": 3.1}, "regions": {"ERCO": {"mape_model": 3.0}}}
    logged = run_metrics(metrics, backtest)
    assert ("mape_model", 3.1, 0) in logged
    assert ("ERCO_mape_model", 3.0, 0) in logged
    assert ("ERCO_monthly_mape_model", 3.0, 1) in logged
    plot_backtest(backtest, tmp_path / "plot.png")
    assert (tmp_path / "plot.png").stat().st_size > 0
