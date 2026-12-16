# syntax=docker/dockerfile:1

FROM public.ecr.aws/docker/library/node:22-slim AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# The expression corpus test (type-checked by the build) reads the shared corpus from tests/.
COPY tests/corpus /build/tests/corpus
RUN npm run build

FROM public.ecr.aws/docker/library/python:3.12-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1
WORKDIR /app

# Dependencies first, for layer caching.
COPY pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY src ./src
RUN uv sync --frozen --no-dev

COPY --from=frontend /build/frontend/dist ./frontend/dist

ENV PATH="/app/.venv/bin:$PATH" \
    AW_ROLE=all \
    PORT=8000
EXPOSE 8000
# exec replaces the shell so uvicorn receives SIGTERM directly.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn autoworkflows.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
