"""El job completo contra un Redis real, con respuestas grabadas de las fuentes."""

from collections.abc import Iterator

import pandas as pd
import pytest
import redis
from conftest import load
from testcontainers.community.redis import RedisContainer

from feature_job.job import run
from feature_job.stores import BAD_RECORDS_KEY, META_KEY, TTL_SECONDS, OfflineStore, OnlineStore
from features.compute import FEATURE_COLUMNS
from features.regions import REGIONS
from sources.http import SourceError

pytestmark = pytest.mark.integration

NOW = pd.Timestamp("2026-12-13T16:26:00Z")
TWO_REGIONS = [REGIONS["ERCO"], REGIONS["PJM"]]


@pytest.fixture(scope="module")
def server() -> Iterator[redis.Redis]:
    with RedisContainer("redis:8-alpine") as container:
        yield container.get_client(decode_responses=True)


@pytest.fixture
def client(server: redis.Redis) -> redis.Redis:
    server.flushall()
    return server


class Demand:
    """Devuelve la respuesta grabada; ``broken`` cambia la serie de una región o lanza un error."""

    def __init__(self, broken=None):
        rows = load("eia_erco.json")["response"]["data"]
        index = pd.to_datetime([r["period"] for r in rows], format="%Y-%m-%dT%H", utc=True)
        self.series = pd.Series([float(r["value"]) for r in rows], index=index)
        self.broken = broken or {}

    def fetch(self, region, start, end):
        change = self.broken.get(region)
        return change(self.series.copy()) if change else self.series


class Weather:
    def forecast(self, region):
        hourly = load("open_meteo_erco.json")["hourly"]
        temps = pd.Series(hourly["temperature_2m"], index=pd.to_datetime(hourly["time"], utc=True))
        return pd.DataFrame({"temp_lead_1d": temps, "temp_lead_2d": temps})


def execute(client, tmp_path, demand, now=NOW):
    return run(
        now, TWO_REGIONS, demand, Weather(), OnlineStore(client), OfflineStore(str(tmp_path))
    )


def test_writes_redis_and_parquet(client, tmp_path):
    assert execute(client, tmp_path, Demand()) == ["ERCO", "PJM"]

    stored = client.hgetall("features:region:ERCO")
    assert set(FEATURE_COLUMNS) <= set(stored)
    assert stored["data_hour"] == "2026-12-13T14:00:00Z"
    assert stored["target_hour"] == "2026-12-14T16:00:00Z"
    assert 0 < client.ttl("features:region:ERCO") <= TTL_SECONDS
    assert client.hgetall(META_KEY)["n_regions"] == "2"

    offline = pd.read_parquet(tmp_path / "features/date=2026-12-13/16.parquet")
    row = offline.set_index("region").loc["ERCO"]
    for name in FEATURE_COLUMNS:
        assert float(stored[name]) == row[name]


def test_running_twice_does_not_duplicate(client, tmp_path):
    execute(client, tmp_path, Demand())
    execute(client, tmp_path, Demand(), now=NOW + pd.Timedelta(minutes=10))
    assert len(list(tmp_path.rglob("*.parquet"))) == 1


def test_bad_region_is_counted_and_does_not_block_the_rest(client, tmp_path):
    def negative(series):
        series.iloc[-5] = -1
        return series

    assert execute(client, tmp_path, Demand({"ERCO": negative})) == ["PJM"]
    assert not client.exists("features:region:ERCO")
    assert client.hgetall(BAD_RECORDS_KEY) == {"ERCO": "1", "PJM": "0"}


def test_source_failure_keeps_the_previous_features(client, tmp_path):
    def down(series):
        raise SourceError("HTTP 503")

    execute(client, tmp_path, Demand())
    before = client.hgetall("features:region:ERCO")
    assert execute(client, tmp_path, Demand({"ERCO": down})) == ["PJM"]
    assert client.hgetall("features:region:ERCO") == before


@pytest.mark.parametrize(("hours_late", "written"), [(1, True), (2, True), (3, False)])
def test_late_data_is_used_only_up_to_the_limit(client, tmp_path, hours_late, written):
    def late(series):
        return series[: NOW.floor("h") - pd.Timedelta(hours=2 + hours_late)]

    result = execute(client, tmp_path, Demand({"ERCO": late}))
    assert ("ERCO" in result) is written
