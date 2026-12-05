# PolicyPilot: FastAPI service + CLI.
FROM python:3.13-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends git curl ca-certificates tesseract-ocr \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /uvx /usr/local/bin/

WORKDIR /app
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY README.md ./
COPY src ./src
COPY scripts ./scripts
COPY cache ./cache
RUN uv sync --frozen --no-dev && chmod +x scripts/*.sh

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=40 \
  CMD curl -fs http://localhost:8000/health || exit 1
ENTRYPOINT ["scripts/docker-entrypoint.sh"]
CMD ["uv", "run", "--no-dev", "policy-pilot", "serve"]
