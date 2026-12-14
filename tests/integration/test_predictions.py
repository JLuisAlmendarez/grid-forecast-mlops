"""De la predicción que guarda la API al error que publica el job, con un Redis real."""

import httpx
import pandas as pd
import pytest

from api.store import Store
from feature_job.predictions import absolute_pct_errors, request_predictions, track
from feature_job.stores import ERROR_KEY, HOURS_24H_KEY, MAPE_24H_KEY, OfflineStore, OnlineStore

YESTERDAY = pd.Timestamp("2026-12-12T16:05:00Z")
TODAY = YESTERDAY + pd.Timedelta(days=1)


def demand(value, end, hours=30):
    return pd.Series(float(value), index=pd.date_range(end=end, periods=hours, freq="h"))


@pytest.mark.integration
def test_error_survives_a_new_cluster(server, tmp_path, monkeypatch):
    client = server.get_client()
    client.flushall()
    online, offline = OnlineStore(client), OfflineStore(str(tmp_path))
    for hour, predicted in ((13, 110.0), (14, 95.0)):
        target = pd.Timestamp(f"2026-12-13T{hour}:00Z").to_pydatetime()
        Store(client).save_prediction("ERCO", target, predicted, "v1")
    track(pd.Timestamp.now("UTC"), {}, online, offline)
    assert len(list(tmp_path.glob("predictions/date=2026-12-13/*.parquet"))) == 2

    client.flushall()  # el clúster se destruyó; Parquet no
    actual = {"ERCO": demand(100, TODAY.floor("h") - pd.Timedelta(hours=2))}
    track(TODAY, actual, online, offline)
    assert float(client.hget(ERROR_KEY, "ERCO")) == pytest.approx(5)
    assert float(client.hget(MAPE_24H_KEY, "ERCO")) == pytest.approx(7.5)
    assert float(client.hget(HOURS_24H_KEY, "ERCO")) == 2

    track(TODAY + pd.Timedelta(days=3), {}, online, offline)
    assert not client.exists(MAPE_24H_KEY)  # no se queda con un valor viejo


def test_regions_already_saved_are_kept(tmp_path):
    offline = OfflineStore(str(tmp_path))
    hour = pd.Timestamp("2026-12-13T14:00Z")

    def row(region, value):
        return pd.DataFrame(
            [
                {
                    "region": region,
                    "target_hour": hour,
                    "demand_mwh": value,
                    "model_version": "v1",
                    "predicted_at": YESTERDAY,
                }
            ]
        )

    for region, value in (("ERCO", 1.0), ("PJM", 2.0), ("ERCO", 3.0)):
        offline.write_predictions(row(region, value))
    saved = offline.read_predictions(hour, hour).set_index("region")["demand_mwh"]
    assert saved.to_dict() == {"ERCO": 3.0, "PJM": 2.0}


def test_only_the_last_24_published_hours_count():
    end = pd.Timestamp("2026-12-13T14:00Z")
    predictions = pd.DataFrame(
        {"target_hour": [end - pd.Timedelta(hours=24), end], "demand_mwh": [500.0, 101.0]}
    )
    errors = absolute_pct_errors(predictions, demand(100, end))
    assert errors.to_list() == pytest.approx([1.0])


def test_an_api_that_is_down_does_not_stop_the_job():
    def answer(request):
        if request.url.path.endswith("PJM"):
            raise httpx.ConnectError("apagada")
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(answer)) as http:
        assert request_predictions(http, "http://api", ["ERCO", "PJM", "CISO"]) == 2
