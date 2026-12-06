#!/usr/bin/env bash
# Idempotent startup: data -> store -> graph index -> change releases -> exec CMD.
set -euo pipefail
cd /app

if [ ! -f data/challenge/data/registry/dms_export.csv ]; then
  echo "[policypilot] fetching challenge data"
  scripts/fetch_data.sh
fi

if [ ! -f var/policypilot.sqlite ]; then
  echo "[policypilot] building version store"
  uv run --no-dev policy-pilot ingest --no-graph
fi

if [ ! -f var/lightrag/kv_store_doc_status.json ]; then
  case "${INDEX_MODE:-download}" in
    download)
      scripts/fetch_index.sh || { echo "[policypilot] index download failed; running keyword retrieval only"; export USE_LIGHTRAG=0; } ;;
    build)
      uv run --no-dev policy-pilot index ;;
    *)
      export USE_LIGHTRAG=0 ;;
  esac
fi

if [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "[policypilot] OPENAI_API_KEY is not set: documents and change feed work, /ask returns 503 until it is set"
fi

if [ "${APPLY_RELEASES:-all}" != "none" ]; then
  # graph updates need the embedding/extraction models; without a key, update the store only
  graph_flag="--graph"
  if [ "${USE_LIGHTRAG:-1}" = "0" ] || [ -z "${OPENAI_API_KEY:-}" ]; then graph_flag="--no-graph"; fi
  uv run --no-dev policy-pilot apply-changes --release "${APPLY_RELEASES:-all}" $graph_flag
fi

if [ "${USE_LIGHTRAG:-1}" != "0" ] && [ -n "${OPENAI_API_KEY:-}" ]; then
  # add any version not yet in the graph (e.g. releases applied while no key was set); no-op otherwise
  uv run --no-dev policy-pilot index || echo "[policypilot] graph catch-up failed; search still uses BM25 + the existing graph"
fi

exec "$@"
