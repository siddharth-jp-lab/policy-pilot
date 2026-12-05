# Plan 7: API, CLI and Docker

- CLI (`uv run policy-pilot …`): ingest, index, ask, apply-changes, changes-log,
  registry-report, eval, status, serve.
- FastAPI: `POST /ask`, `GET /documents/{id}`, `GET /changes`, `POST /changes/apply`,
  `GET /health`, plus a one-page web UI at `/`.
- `docker compose up` runs an idempotent entrypoint: fetch data if missing → build the
  version store if missing → download the prebuilt LightRAG index (or build it with
  `INDEX_MODE=build`) → apply change releases → serve on :8000. State lives in mounted
  volumes (`./data`, `./var`, `./cache`), so restarts are instant.
