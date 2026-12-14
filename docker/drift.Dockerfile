# Antes hay que bajar la referencia del champion: uv run python -m training.champion models
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-default-groups --extra azure --extra monitoring --no-install-project
COPY src ./src
RUN uv sync --frozen --no-default-groups --extra azure --extra monitoring --no-editable

FROM python:3.13-slim
# Parches de Debian que la imagen base aún no trae. pip se quita porque el job no lo usa.
RUN apt-get update && apt-get upgrade -y && apt-get clean && pip uninstall -y pip
COPY --from=build /app/.venv /app/.venv
COPY models/reference.parquet /app/reference.parquet
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 REFERENCE_PATH=/app/reference.parquet \
    HOME=/tmp
USER 65532:65532
ENTRYPOINT ["drift-job"]
