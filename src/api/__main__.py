"""Arranca la API. Se configura con variables de entorno."""

import os
import signal
import sys
from pathlib import Path
from types import FrameType

import redis
import uvicorn
from prometheus_client import CollectorRegistry, start_http_server

from api.app import create_app
from api.model import Model
from api.store import Store
from telemetry import configure


def _exit(_signal: int, _frame: FrameType | None) -> None:
    sys.exit(0)


def main() -> None:
    # uvicorn repite SIGTERM al terminar: sin esto, el proceso muere sin enviar las últimas trazas.
    signal.signal(signal.SIGTERM, _exit)
    flush = configure("api")
    client = redis.Redis.from_url(  # pyright: ignore[reportUnknownMemberType]
        os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2
    )
    registry = CollectorRegistry()
    # Si el modelo no es compatible, falla aquí y Kubernetes conserva la versión anterior.
    app = create_app(
        Model(Path(os.environ["MODEL_PATH"])),
        Store(client),
        requests_per_minute=int(os.environ.get("REQUESTS_PER_MINUTE", "60")),
        registry=registry,
    )
    # En otro puerto, para que el Gateway no las pueda publicar.
    start_http_server(int(os.environ.get("METRICS_PORT", "9000")), registry=registry)
    # La IP del cliente la resuelve api.app.client_ip.
    # log_config=None: sus mensajes pasan por los logs en JSON.
    # RequestMetrics reemplaza al access log.
    try:
        uvicorn.run(
            app,
            host="0.0.0.0",
            port=8000,
            proxy_headers=False,
            server_header=False,
            access_log=False,
            log_config=None,
        )
    finally:
        flush()


if __name__ == "__main__":
    main()
