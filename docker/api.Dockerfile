# Antes hay que bajar el modelo: uv run python -m training.champion models/champion.onnx
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-default-groups --extra api --no-install-project
COPY src ./src
RUN uv sync --frozen --no-default-groups --extra api --no-editable

FROM python:3.13-slim
# Parches de Debian que la imagen base aún no trae. pip se quita porque la API no lo usa.
RUN apt-get update && apt-get upgrade -y && apt-get clean && pip uninstall -y pip
COPY --from=build /app/.venv /app/.venv
COPY models/champion.onnx /app/model.onnx
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 MODEL_PATH=/app/model.onnx
USER 65532:65532
EXPOSE 8000
ENTRYPOINT ["api"]
