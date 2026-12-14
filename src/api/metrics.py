"""Métricas de Prometheus: las de los requests y las que el job dejó en Redis."""

import logging
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import redis
from prometheus_client import CollectorRegistry, Counter, Histogram
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api.store import Store

log = logging.getLogger("api.request")

# Más fino alrededor de 50 ms, el límite de la alerta de latencia.
BUCKETS = (0.005, 0.01, 0.015, 0.02, 0.03, 0.04, 0.05, 0.075, 0.1, 0.25, 0.5, 1, 2.5)


class StoreCollector(Collector):
    """Lee Redis en cada consulta de Prometheus, así que no depende de que haya tráfico."""

    def __init__(self, store: Store, backtest_mape: dict[str, float]) -> None:
        self._store = store
        self._backtest_mape = backtest_mape

    def describe(self) -> Iterator[GaugeMetricFamily]:
        return iter(())  # no consultar Redis al registrarse

    def collect(self) -> Iterator[GaugeMetricFamily]:
        yield _by_region(
            "model_backtest_mape_pct", "MAPE del modelo en el backtesting", self._backtest_mape
        )
        try:
            saved = self._store.monitoring()
        except redis.RedisError as error:
            log.warning("no se pudieron leer las métricas de Redis: %s", error)
            return
        now = datetime.now(UTC)
        ages = {region: (now - hour).total_seconds() for region, hour in saved.data_hours.items()}
        yield _by_region("feature_age_seconds", "Antigüedad de la última demanda usada", ages)
        yield _by_region(
            "prediction_abs_pct_error", "Error (%) de la última hora cumplida", saved.error
        )
        yield _by_region("prediction_mape_24h_pct", "MAPE de las últimas 24 horas", saved.mape_24h)
        yield _by_region("prediction_hours_24h", "Horas que cuenta ese MAPE", saved.hours_24h)
        yield _by_region(
            "feature_drift_share", "Parte de las columnas con drift, de 0 a 1", saved.drift_share
        )
        scores = GaugeMetricFamily(
            "feature_drift_score",
            "Distancia entre lo servido y la referencia, en desviaciones estándar",
            labels=["region", "column"],
        )
        for (region, column), value in saved.drift_score.items():
            scores.add_metric([region, column], value)
        yield scores


def _by_region(name: str, text: str, values: dict[str, float]) -> GaugeMetricFamily:
    family = GaugeMetricFamily(name, text, labels=["region"])
    for region, value in values.items():
        family.add_metric([region], value)
    return family


class RequestMetrics:
    """Middleware: mide cada request y deja una línea de log con su trace_id."""

    def __init__(self, app: ASGIApp, registry: CollectorRegistry) -> None:
        self._app = app
        self._duration = Histogram(
            "http_request_duration_seconds",
            "Duración de los requests",
            ["route", "status"],
            buckets=BUCKETS,
            registry=registry,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == "/health":
            await self._app(scope, receive, send)
            return
        status = 500

        async def record(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        start = time.perf_counter()
        try:
            await self._app(scope, receive, record)
        finally:
            seconds = time.perf_counter() - start
            # La plantilla y no la dirección: una dirección inventada crearía una serie nueva.
            route = getattr(scope.get("route"), "path", "otra")
            self._duration.labels(route, str(status)).observe(seconds)
            log.info(
                "request",
                extra={"route": route, "status": status, "duration_ms": round(seconds * 1000, 1)},
            )


def lookup_counter(registry: CollectorRegistry) -> Counter:
    return Counter(
        "feature_lookups",
        "Lecturas de features, por resultado",
        ["region", "result"],  # hit o miss
        registry=registry,
    )
