"""Lo que la API promete a quien la usa. El Redis es falso; el real se prueba en integration."""

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import redis
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry
from sklearn.ensemble import HistGradientBoostingRegressor

from api.app import create_app
from api.model import IncompatibleModelError, Model, model_row
from api.store import Store
from features.compute import FEATURE_COLUMNS, FEATURE_VERSION
from features.matrix import MODEL_COLUMNS, model_matrix
from features.regions import REGIONS
from training.champion import stamp
from training.export import convert

SNAPSHOT = Path(__file__).parent / "openapi.json"
ROW = {
    **dict.fromkeys(FEATURE_COLUMNS, "1.0"),
    "demand_same_hour_avg_7d": "50000.0",
    "target_hour": "2026-12-14T16:00:00Z",
    "data_hour": "2026-12-13T14:00:00Z",
    "computed_at": "2026-12-13T16:05:00Z",
    "feature_version": FEATURE_VERSION,
}


class FakeRedis:
    """Los comandos que usa Store."""

    def __init__(self):
        self.hashes = {"features:region:ERCO": dict(ROW)}
        self.counts = {}
        self.down = False

    def ping(self):
        if self.down:
            raise redis.ConnectionError
        return True

    def hgetall(self, key):
        self.ping()
        return {k.encode(): v.encode() for k, v in self.hashes.get(key, {}).items()}

    def pipeline(self, transaction=True):
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, server):
        self.server, self.results = server, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def hset(self, key, mapping):
        self.server.hashes[key] = mapping

    def hgetall(self, key):
        self.results.append(self.server.hgetall(key))

    def incr(self, key):
        self.server.counts[key] = self.server.counts.get(key, 0) + 1
        self.results.append(self.server.counts[key])

    def expire(self, key, seconds):
        assert seconds > 0

    def execute(self):
        self.server.ping()
        return self.results


@pytest.fixture(scope="session")
def onnx() -> bytes:
    """Un modelo que siempre predice 1.02 veces el nivel de la región."""
    matrix = np.random.default_rng(0).random((50, len(MODEL_COLUMNS)), dtype=np.float32)
    return convert(HistGradientBoostingRegressor(max_iter=2).fit(matrix, np.full(50, 1.02)), "x")


@pytest.fixture
def model(onnx, tmp_path) -> Model:
    path = tmp_path / "model.onnx"
    path.write_bytes(stamp(onnx, "v3", {"ERCO": 3.07}))
    return Model(path)


@pytest.fixture
def server() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
def client(model, server) -> TestClient:
    return TestClient(create_app(model, Store(server), requests_per_minute=3))


def test_predict(client, server):
    response = client.get("/predict/ERCO")
    assert response.status_code == 200
    body = response.json()
    assert body.pop("features_age_s") >= 0
    assert body == {
        "region": "ERCO",
        "target_hour": "2026-12-14T16:00:00Z",
        "demand_mwh": 51000.0,
        "model_version": "v3",
    }
    saved = server.hashes["pred:ERCO:2026-12-14T16"]
    assert (saved["demand_mwh"], saved["model_version"]) == ("51000.0", "v3")


def test_features(client):
    body = client.get("/features/ERCO").json()
    assert set(body["features"]) == set(FEATURE_COLUMNS)
    assert body["feature_version"] == FEATURE_VERSION
    assert body["data_hour"] == "2026-12-13T14:00:00Z"


def test_unknown_region(client):
    response = client.get("/predict/TEXAS")
    assert response.status_code == 404
    assert "ERCO" in response.json()["detail"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"feature_version": "0"}, "versión 0"),
        ({"temp_fc_c": "no es número"}, "incompletas"),
        (None, "vigentes"),
    ],
)
def test_rejects_features_it_cannot_use(client, server, change, reason):
    if change is None:
        server.hashes.clear()
    else:
        server.hashes["features:region:ERCO"] |= change
    for path in ("/predict/ERCO", "/features/ERCO"):
        response = client.get(path)
        assert response.status_code == 503
        assert reason in response.json()["detail"]
    assert not any(key.startswith("pred:") for key in server.hashes)


def test_health_reports_redis(client, server):
    assert client.get("/health").json() == {
        "status": "ok",
        "model_version": "v3",
        "feature_version": FEATURE_VERSION,
        "redis": True,
    }
    server.down = True
    response = client.get("/health")
    assert (response.status_code, response.json()["status"]) == (503, "unavailable")
    assert client.get("/predict/ERCO").status_code == 503


def test_rate_limit_is_per_ip_and_cannot_be_spoofed(client):
    def get(forwarded):
        return client.get("/predict/ERCO", headers={"x-forwarded-for": forwarded})

    # El cliente inventa la primera IP; el Gateway agrega la verdadera al final.
    codes = [get(f"1.1.1.{n}, 9.9.9.9").status_code for n in range(4)]
    assert codes == [200, 200, 200, 429]
    blocked = get("9.9.9.9")
    assert 0 < int(blocked.headers["retry-after"]) <= 60
    assert get("8.8.8.8").status_code == 200
    assert client.get("/health", headers={"x-forwarded-for": "9.9.9.9"}).status_code == 200


def test_limit_can_be_turned_off(model, server):
    client = TestClient(create_app(model, Store(server), requests_per_minute=0))
    assert {client.get("/predict/ERCO").status_code for _ in range(10)} == {200}


@pytest.mark.parametrize(
    ("before", "after", "reason"),
    [
        (b"feature_version", b"feature_versiox", "features"),
        (b"temp_fc_c", b"temp_fc_x", "columnas"),
    ],
)
def test_incompatible_model_does_not_load(onnx, tmp_path, before, after, reason):
    path = tmp_path / "model.onnx"
    path.write_bytes(stamp(onnx, "v3", {"ERCO": 3.07}).replace(before, after))
    with pytest.raises(IncompatibleModelError, match=reason):
        Model(path)


@pytest.mark.parametrize("region", REGIONS)
def test_row_is_the_same_as_in_training(region):
    values = np.random.default_rng(1).uniform(1, 1000, len(FEATURE_COLUMNS))
    features = dict(zip(FEATURE_COLUMNS, map(float, values), strict=True))
    expected = model_matrix(pd.DataFrame([{**features, "region": region}]))
    np.testing.assert_array_equal(model_row(region, features), expected)


def test_model_without_version_does_not_load(onnx, tmp_path):
    path = tmp_path / "model.onnx"
    path.write_bytes(onnx)
    with pytest.raises(IncompatibleModelError, match="model_version"):
        Model(path)


@pytest.fixture
def registry() -> CollectorRegistry:
    return CollectorRegistry()


@pytest.fixture
def measured(model, server, registry) -> TestClient:
    return TestClient(create_app(model, Store(server), requests_per_minute=0, registry=registry))


def test_requests_are_measured_by_route(measured, registry, caplog):
    with caplog.at_level(logging.INFO, logger="api.request"):
        for path in ("/predict/ERCO", "/predict/TEXAS", "/predict/PJM", "/health", "/nada"):
            measured.get(path)

    def count(route, status):
        labels = {"route": route, "status": status}
        return registry.get_sample_value("http_request_duration_seconds_count", labels)

    assert count("/predict/{region}", "200") == 1
    assert count("/predict/{region}", "404") == 1
    assert count("/predict/{region}", "503") == 1
    assert count("otra", "404") == 1  # una dirección inventada no crea una serie nueva
    assert len(caplog.records) == 4  # /health no se mide ni se registra
    lookups = "feature_lookups_total"
    assert registry.get_sample_value(lookups, {"region": "ERCO", "result": "hit"}) == 1
    assert registry.get_sample_value(lookups, {"region": "PJM", "result": "miss"}) == 1


def test_monitoring_metrics_come_from_redis(measured, registry, server):
    hour = datetime.now(UTC) - timedelta(hours=2)
    server.hashes |= {
        "metrics:data_hour": {"ERCO": hour.strftime("%Y-%m-%dT%H:%M:%SZ")},
        "metrics:prediction_mape_24h": {"ERCO": "4.5"},
        "metrics:feature_drift_share": {"ERCO": "0.6"},
        "metrics:feature_drift_score": {"ERCO:temp_fc_c": "1.7"},
    }
    erco = {"region": "ERCO"}
    assert registry.get_sample_value("feature_age_seconds", erco) == pytest.approx(7200, abs=30)
    assert registry.get_sample_value("prediction_mape_24h_pct", erco) == 4.5
    assert registry.get_sample_value("feature_drift_share", erco) == 0.6
    assert registry.get_sample_value("feature_drift_score", erco | {"column": "temp_fc_c"}) == 1.7
    assert registry.get_sample_value("model_backtest_mape_pct", erco) == 3.07

    server.down = True  # las métricas que no dependen de Redis se siguen publicando
    assert registry.get_sample_value("feature_age_seconds", erco) is None
    assert registry.get_sample_value("model_backtest_mape_pct", erco) == 3.07


def test_openapi_did_not_change(client):
    """Si cambió a propósito: borra openapi.json, corre esto dos veces y revisa el diff."""
    current = client.get("/openapi.json").json()
    if not SNAPSHOT.exists():
        SNAPSHOT.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n")
        pytest.fail("se escribió openapi.json; revísalo y vuelve a correr")
    assert current == json.loads(SNAPSHOT.read_text())
