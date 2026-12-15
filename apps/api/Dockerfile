# Build from the repository root: docker build -f apps/api/Dockerfile .
FROM python:3.14-slim-trixie AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/venv UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never \
    PATH=/venv/bin:$PATH \
    FORWARDED_ALLOW_IPS=127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16
# The app has its own environment, so the system pip is only something to patch.
RUN useradd --uid 10001 --create-home app && pip uninstall --yes --root-user-action=ignore pip

FROM base AS deps
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
WORKDIR /repo
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml apps/api/
COPY packages/connector-sdk/pyproject.toml packages/connector-sdk/
COPY packages/connector-jira/pyproject.toml packages/connector-jira/
COPY packages/connector-servicenow/pyproject.toml packages/connector-servicenow/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --package supportapp --no-install-workspace --no-dev

FROM deps AS sources
COPY packages/connector-sdk packages/connector-sdk
COPY packages/connector-jira packages/connector-jira
COPY packages/connector-servicenow packages/connector-servicenow
COPY apps/api apps/api

FROM sources AS build
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --package supportapp --no-editable --no-dev

# Development and test image: dev tools, source installed as editable.
FROM sources AS dev
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --package supportapp
WORKDIR /repo/apps/api
RUN chown -R app:app /repo/apps/api /repo/packages
# Ruff would put its cache in /repo, which the app user cannot write to.
ENV RUFF_CACHE_DIR=/tmp/ruff-cache
USER app
CMD ["uvicorn", "supportapp.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-dir", "src", "--reload-dir", "/repo/packages", "--timeout-graceful-shutdown", "1"]

FROM base AS runtime
WORKDIR /app
COPY --from=build /venv /venv
COPY apps/api/alembic.ini ./
COPY apps/api/migrations migrations
USER app
EXPOSE 8000
# Open live update streams never finish by themselves, so do not wait long for them.
CMD ["uvicorn", "supportapp.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "5"]
