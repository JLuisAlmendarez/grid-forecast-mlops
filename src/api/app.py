"""Las rutas de la API."""

import logging
import time
from datetime import UTC, datetime
from typing import Annotated, Literal

import redis
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from prometheus_client import CollectorRegistry
from pydantic import AwareDatetime, BaseModel

from api.metrics import RequestMetrics, StoreCollector, lookup_counter
from api.model import Model
from api.store import RATE_WINDOW_SECONDS, FeaturesUnavailableError, RegionFeatures, Store
from features.compute import FEATURE_VERSION
from features.regions import REGIONS

log = logging.getLogger(__name__)


class Prediction(BaseModel):
    region: str
    target_hour: AwareDatetime
    demand_mwh: float
    model_version: str
    features_age_s: int


class Features(BaseModel):
    region: str
    target_hour: AwareDatetime
    data_hour: AwareDatetime
    computed_at: AwareDatetime
    feature_version: str
    features: dict[str, float]


class Health(BaseModel):
    status: Literal["ok", "unavailable"]
    model_version: str
    feature_version: str
    redis: bool


class Problem(BaseModel):
    detail: str


def client_ip(request: Request) -> str:
    """La IP que vio el Gateway. Es la última de la lista: las anteriores las escribe el cliente."""
    forwarded = request.headers.get("x-forwarded-for", "")
    last = forwarded.rsplit(",", 1)[-1].strip()
    return last or (request.client.host if request.client else "desconocida")


def create_app(
    model: Model, store: Store, requests_per_minute: int, registry: CollectorRegistry | None = None
) -> FastAPI:
    """Con ``requests_per_minute=0`` no hay límite. Las métricas quedan en ``registry``."""
    registry = registry or CollectorRegistry()
    registry.register(StoreCollector(store, model.backtest_mape))
    lookups = lookup_counter(registry)
    app = FastAPI(
        title="Grid Forecast",
        version="1",
        description="Demanda eléctrica por región, 24 horas adelante.",
    )

    def limit(request: Request) -> None:
        if requests_per_minute and store.count_request(client_ip(request)) > requests_per_minute:
            wait = RATE_WINDOW_SECONDS - int(time.time()) % RATE_WINDOW_SECONDS
            raise HTTPException(
                429,
                f"máximo {requests_per_minute} requests por minuto",
                headers={"Retry-After": str(wait)},
            )

    def region_features(region: str) -> RegionFeatures:
        if region not in REGIONS:
            raise HTTPException(404, f"región desconocida; usa una de {', '.join(REGIONS)}")
        try:
            found = store.features(region)
            lookups.labels(region, "hit").inc()
            return found
        except FeaturesUnavailableError as error:
            lookups.labels(region, "miss").inc()
            raise HTTPException(503, f"{region}: {error}") from error

    def redis_down(_request: Request, error: Exception) -> Response:
        log.error("Redis no responde: %s", error)
        return JSONResponse({"detail": "el almacén de features no responde"}, 503)

    app.add_exception_handler(redis.RedisError, redis_down)
    limited = APIRouter(
        dependencies=[Depends(limit)],
        responses={
            404: {"model": Problem, "description": "La región no existe"},
            429: {"model": Problem, "description": "Demasiados requests desde la misma IP"},
            503: {"model": Problem, "description": "No hay features vigentes o compatibles"},
        },
    )

    @limited.get("/predict/{region}")
    def predict(
        region: str, loaded: Annotated[RegionFeatures, Depends(region_features)]
    ) -> Prediction:  # pyright: ignore[reportUnusedFunction]
        """Demanda pronosticada para dentro de 24 horas."""
        demand = round(model.predict(region, loaded.values), 1)
        store.save_prediction(region, loaded.target_hour, demand, model.version)
        return Prediction(
            region=region,
            target_hour=loaded.target_hour,
            demand_mwh=demand,
            model_version=model.version,
            features_age_s=int((datetime.now(UTC) - loaded.computed_at).total_seconds()),
        )

    @limited.get("/features/{region}")
    def features(
        region: str, loaded: Annotated[RegionFeatures, Depends(region_features)]
    ) -> Features:  # pyright: ignore[reportUnusedFunction]
        """Las features con las que se calcula la predicción."""
        return Features(
            region=region,
            target_hour=loaded.target_hour,
            data_hour=loaded.data_hour,
            computed_at=loaded.computed_at,
            feature_version=FEATURE_VERSION,
            features=loaded.values,
        )

    @app.get("/health", responses={503: {"model": Health, "description": "Redis no responde"}})
    def health(response: Response) -> Health:  # pyright: ignore[reportUnusedFunction]
        """La usan Kubernetes, para saber si el pod puede recibir tráfico, y el smoke test."""
        available = store.ping()
        if not available:
            response.status_code = 503
        return Health(
            status="ok" if available else "unavailable",
            model_version=model.version,
            feature_version=FEATURE_VERSION,
            redis=available,
        )

    app.include_router(limited)
    app.add_middleware(RequestMetrics, registry=registry)
    # Va por fuera de RequestMetrics, así que sus logs ya llevan el trace_id.
    FastAPIInstrumentor.instrument_app(
        app, excluded_urls="/health", exclude_spans=["send", "receive"]
    )
    return app
