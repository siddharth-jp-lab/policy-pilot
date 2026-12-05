# policy-pilot

PolicyPilot answers Reg E / Reg Z dispute-rule questions over Harborline Bank's 364 changing,
conflicting documents, for any as-of date, with verified citations. Challenge brief:
https://github.com/fnusatvik07/p1-policypilot (data fetched into `data/challenge/`).

Python 3.13 package managed with **uv** (src layout: `src/policy_pilot/`).

## Commands
- Install / sync deps: `uv sync`
- Add a dependency: `uv add <pkg>` (dev-only: `uv add --dev <pkg>`)
- Fetch challenge data: `scripts/fetch_data.sh`
- Ingest (store + LightRAG graph): `uv run policy-pilot ingest` (`--no-graph` for store only)
- Ask: `uv run policy-pilot ask "question" --as-of 2026-11-23`
- Apply change releases: `uv run policy-pilot apply-changes`
- Evaluate: `uv run policy-pilot eval --run NAME`
- Serve API + UI: `uv run policy-pilot serve`, or `docker compose up`
- Tests: `uv run pytest`
- Lint: `uv run ruff check .` (autofix: `uv run ruff check --fix .`)
- Format: `uv run ruff format .`

## Layout
- `ingest/`: parsers (docx/pdf/OCR/html/eml/xlsx/pptx), metadata extraction, corpus build
  and validity windows
- `store.py`: SQLite source of truth (versions, chunks+FTS5, edges, change_events,
  registry_checks)
- `index.py`: LightRAG graph index (one LightRAG doc per version, id = `DOC@version`)
- `retrieval.py`: BM25 + LightRAG fused with RRF, filtered by `Version.status_at(as_of)`
- `agent.py`: Responses API tool loop; `citations.py` verifies every quote
- `changes.py`: change-feed processor; `evaluation.py`: eval harness
- `tools/`: business-day calendar, case DB (read-only), regulation text
- `docs/plans/`: one plan per feature, written before building it

## Conventions
- Always go through uv: never `pip install` or call `.venv/bin/python` directly; use `uv run`.
- Never hand-edit `uv.lock`; change deps via `uv add` / `uv remove`.
- Package code lives in `src/policy_pilot/`; tests in `tests/` named `test_*.py`.
- Before finishing a change, run `uv run ruff format . && uv run ruff check . && uv run pytest`.
- Secrets go in `.env` (gitignored); never commit them.
- LLM provider is OpenAI (the only key available); models are configured in `config.py` via
  env vars.
- Write a plan in `docs/plans/` before building a new feature (use plan mode when
  interactive).
- Domain rules: the document's own metadata beats the DMS registry. Unofficial copies never
  govern. Never answer from a version that was not in force on the as-of date. Compute dates
  with `tools/calendar.py`, never by hand.
- Never change data in `data/challenge/`; the change feed writes to the working copy in
  `var/corpus/`.
