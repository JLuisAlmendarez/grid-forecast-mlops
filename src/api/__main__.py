"""Arranca la API. Se configura con variables de entorno."""

import os
from pathlib import Path

import redis
import uvicorn

from api.app import create_app
from api.model import Model
from api.store import Store


def main() -> None:
    client = redis.Redis.from_url(  # pyright: ignore[reportUnknownMemberType]
        os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2
    )
    # Si el modelo no es compatible, falla aquí y Kubernetes conserva la versión anterior.
    app = create_app(
        Model(Path(os.environ["MODEL_PATH"])),
        Store(client),
        requests_per_minute=int(os.environ.get("REQUESTS_PER_MINUTE", "60")),
    )
    # La IP del cliente la resuelve api.app.client_ip.
    uvicorn.run(app, host="0.0.0.0", port=8000, proxy_headers=False, server_header=False)


if __name__ == "__main__":
    main()
