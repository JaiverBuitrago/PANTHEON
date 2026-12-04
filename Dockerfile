FROM ghcr.io/astral-sh/uv:0.13.8 AS uv

FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:${PATH}" \
    PANTHEON_DATA_DIR=/app/data \
    PANTHEON_LOG_DIR=/app/logs \
    PANTHEON_SQLITE_PATH=/app/data/pantheon.db

WORKDIR /app

COPY --from=uv /uv /uvx /bin/

RUN groupadd --gid 10001 pantheon \
    && useradd --uid 10001 --gid pantheon --no-create-home \
        --shell /usr/sbin/nologin pantheon

COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable \
    && mkdir -p /app/data /app/logs \
    && chown -R pantheon:pantheon /app/data /app/logs

USER pantheon

CMD ["python", "-m", "pantheon"]
