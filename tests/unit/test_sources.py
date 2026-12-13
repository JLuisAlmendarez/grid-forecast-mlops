import httpx
import pandas as pd
import pytest
from conftest import load

from features.regions import REGIONS
from sources import eia, history
from sources.eia import EiaClient
from sources.http import ATTEMPTS, SourceError, get_json
from sources.open_meteo import OpenMeteoClient

START, END = pd.Timestamp("2026-12-05T16:00Z"), pd.Timestamp("2026-12-13T16:00Z")


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_eia_parses_a_recorded_response():
    requests: list[httpx.Request] = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=load("eia_erco.json"))

    demand = EiaClient(client(handler), "secreta").fetch("ERCO", START, END)
    assert len(demand) == 192
    assert demand.index[0] == START
    assert demand[pd.Timestamp("2026-12-13T15:00Z")] == 49149
    assert requests[0].headers["X-Api-Key"] == "secreta"
    assert "secreta" not in str(requests[0].url)


def test_eia_follows_pages_and_keeps_nulls(monkeypatch):
    monkeypatch.setattr(eia, "PAGE_SIZE", 2)
    rows = [{"period": f"2026-01-01T0{h}", "value": v} for h, v in enumerate(["1", None, "3"])]

    def handler(request):
        offset = int(request.url.params["offset"])
        body = {"response": {"total": "3", "data": rows[offset : offset + 2]}}
        return httpx.Response(200, json=body)

    demand = EiaClient(client(handler), "k").fetch("ERCO", START, END)
    assert demand.isna().tolist() == [False, True, False]


def test_eia_reports_a_changed_format():
    with pytest.raises(SourceError, match="formato"):
        EiaClient(client(lambda _: httpx.Response(200, json={})), "k").fetch("ERCO", START, END)


def test_open_meteo_parses_recorded_responses():
    def handler(request):
        previous = request.url.host.startswith("previous-runs")
        name = "open_meteo_previous_runs_erco.json" if previous else "open_meteo_erco.json"
        return httpx.Response(200, json=load(name))

    weather = OpenMeteoClient(client(handler))
    current = weather.forecast(REGIONS["ERCO"])
    assert len(current) == 5 * 24
    assert current["temp_lead_1d"].equals(current["temp_lead_2d"])
    past = weather.previous_runs(REGIONS["ERCO"], "2026-12-01", "2026-12-02")
    assert len(past) == 48
    assert not past["temp_lead_1d"].equals(past["temp_lead_2d"])


def test_retries_transient_errors_and_then_succeeds():
    responses = iter([httpx.Response(503), httpx.Response(429), httpx.Response(200, json={"a": 1})])
    waits: list[float] = []
    body = get_json(client(lambda _: next(responses)), "https://x.test", [], sleep=waits.append)
    assert body == {"a": 1}
    assert waits == [2, 4]


@pytest.mark.parametrize(("status", "calls"), [(503, ATTEMPTS), (403, 1)])
def test_gives_up(status, calls):
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(status)

    with pytest.raises(SourceError, match=str(status)):
        get_json(client(handler), "https://x.test", [], sleep=lambda _: None)
    assert len(seen) == calls


def test_history_writes_both_datasets(tmp_path):
    def handler(request):
        if "eia.gov" in request.url.host:
            return httpx.Response(200, json=load("eia_erco.json"))
        return httpx.Response(200, json=load("open_meteo_previous_runs_erco.json"))

    http = client(handler)
    demand, temperature = history.download(
        EiaClient(http, "k"), OpenMeteoClient(http), "2026-12-05", "2026-12-13", tmp_path
    )
    assert list(pd.read_parquet(demand)) == ["hour", "demand_mwh", "eia_forecast_mwh", "region"]
    assert len(pd.read_parquet(demand)) == 192 * len(REGIONS)
    assert pd.read_parquet(temperature)["region"].nunique() == len(REGIONS)
