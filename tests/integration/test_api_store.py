"""Lo que escribe el job lo lee la API, con un Redis real."""

import pandas as pd
import pytest
import redis
from testcontainers.community.redis import RedisContainer

from api.store import PREDICTION_TTL_SECONDS, FeaturesUnavailableError, Store
from feature_job.stores import OnlineStore
from features.compute import FEATURE_COLUMNS

pytestmark = pytest.mark.integration

NOW = pd.Timestamp("2026-12-13T16:05:00Z")


@pytest.fixture
def client(server: RedisContainer) -> redis.Redis:
    client = server.get_client()
    client.flushall()
    return client


def test_api_reads_what_the_job_writes(client):
    row = {name: float(n) for n, name in enumerate(FEATURE_COLUMNS)} | {
        "region": "ERCO",
        "target_hour": pd.Timestamp("2026-12-14T16:00:00Z"),
        "data_hour": pd.Timestamp("2026-12-13T14:00:00Z"),
    }
    OnlineStore(client).write_region(row, computed_at=NOW)
    loaded = Store(client).features("ERCO")
    assert loaded.values == {name: row[name] for name in FEATURE_COLUMNS}
    assert (loaded.target_hour, loaded.computed_at) == (row["target_hour"], NOW)


def test_expired_features_are_unavailable(client):
    with pytest.raises(FeaturesUnavailableError):
        Store(client).features("ERCO")


def test_predictions_expire(client):
    target = pd.Timestamp("2026-12-14T16:00:00Z").to_pydatetime()
    Store(client).save_prediction("ERCO", target, 51000.5, "v3")
    key = "pred:ERCO:2026-12-14T16"
    assert client.hgetall(key)[b"demand_mwh"] == b"51000.5"
    assert 0 < client.ttl(key) <= PREDICTION_TTL_SECONDS


def test_requests_are_counted_per_ip(client):
    store = Store(client)
    assert store.ping()
    assert store.count_request("9.9.9.9") == 1
    assert store.count_request("9.9.9.9") in (1, 2)  # 1 si justo cambió el minuto
    assert store.count_request("8.8.8.8") == 1
    assert all(0 < client.ttl(key) <= 60 for key in client.keys("rate:*"))
