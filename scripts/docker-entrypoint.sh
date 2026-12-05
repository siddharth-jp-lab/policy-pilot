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

if [ "${APPLY_RELEASES:-all}" != "none" ]; then
  graph_flag="--graph"
  [ "${USE_LIGHTRAG:-1}" = "0" ] && graph_flag="--no-graph"
  uv run --no-dev policy-pilot apply-changes --release "${APPLY_RELEASES:-all}" $graph_flag
fi

exec "$@"
