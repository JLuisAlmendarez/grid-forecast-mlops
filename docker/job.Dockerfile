FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-default-groups --extra azure --no-install-project
COPY src ./src
RUN uv sync --frozen --no-default-groups --extra azure --no-editable

FROM python:3.13-slim
# Parches de Debian que la imagen base aún no trae. pip se quita porque el job no lo usa.
RUN apt-get update && apt-get upgrade -y && apt-get clean && pip uninstall -y pip
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
USER 65532:65532
ENTRYPOINT ["feature-job"]
