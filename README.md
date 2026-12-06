# PolicyPilot

Ask any question about Harborline Bank's Reg E / Reg Z dispute rules **for any date** and get
a short answer, the governing document and version, exact quotes (checked in code against the
source text), and the regulation references.

The corpus is messy on purpose: 364 documents from 5 systems, several versions each,
renumbered procedures, unofficial copies, temporary exceptions, a DMS registry that is wrong in
places, a case database, and a change feed of 3 releases. The synthetic dataset is fetched
from [fnusatvik07/p1-policypilot](https://github.com/fnusatvik07/p1-policypilot) by
`scripts/fetch_data.sh`; it is never committed here.

```
question + as-of date
        │
        ▼
 ┌─────────────── agent (OpenAI Responses API, gpt-5.5) ───────────────┐
 │ search_documents ─► BM25 (SQLite FTS5) ⊕ LightRAG graph+vectors      │
 │                      └─ filtered by each version's status on as-of   │
 │ read_document / list_versions / related_documents                    │
 │ compute_deadline / elapsed_days  (Fed holiday calendar)              │
 │ lookup_case / query_case_database (read-only SQL)                    │
 │ regulation_text / official_interpretation (Reg E, Reg Z by date)     │
 │ submit_answer ─► citation checker (quote must be in that version)    │
 └──────────────────────────────────────────────────────────────────────┘
        │
        ▼
answer · citations [{doc_id, version, quote}] · reg_refs · refused
```

See [submission/ARCHITECTURE.md](submission/ARCHITECTURE.md) for the design and
[submission/EVAL_REPORT.md](submission/EVAL_REPORT.md) for results.

## Quick start (Docker)

```sh
cp .env.example .env          # put your OPENAI_API_KEY in it
docker compose up             # fetch data → ingest → apply releases → serve :8000
```

Open http://localhost:8000 for the UI, or call the API:

```sh
curl -s localhost:8000/ask -H 'content-type: application/json' \
  -d '{"question": "What is the auto-provisional credit threshold for debit card claims?", "as_of": "2026-12-02"}'
```

The first start fetches the dataset and builds the version store (about a minute,
plus about 2 minutes of one-time OCR calls if `cache/ocr` is missing). It then downloads the
prebuilt LightRAG index (`INDEX_MODE=download`, the default). Set `INDEX_MODE=build` to build
the graph yourself (about 1 hour of gpt-5.4-mini calls), or `INDEX_MODE=off` for BM25-only
retrieval. `APPLY_RELEASES=none` starts at the pre-release state. All state lives in `./var`,
so restarts are instant.

## Local (uv)

```sh
uv sync
scripts/fetch_data.sh                        # sparse clone of data/ changes/ eval/
uv run policy-pilot ingest                   # ONE command to ingest (store + graph)
uv run policy-pilot ask "Which queue gets elder-exploitation fraud referrals?" --as-of 2026-11-23
```

Other commands:

| Command | What it does |
|---|---|
| `uv run policy-pilot ingest --no-graph` | Version store only (no OpenAI calls except cached OCR) |
| `uv run policy-pilot index` | Build or resume the LightRAG index |
| `scripts/fetch_index.sh` | Download the prebuilt LightRAG index instead (GitHub release `index-v1`) |
| `uv run policy-pilot apply-changes [--release release-01]` | Apply change releases in order (idempotent) |
| `uv run policy-pilot changes-log` | Write `submission/changes_applied.md` |
| `uv run policy-pilot registry-report` | Write `submission/registry_checks.md` (DMS registry vs the documents) |
| `uv run policy-pilot eval --run NAME [--ids Q001,Q002]` | Run and score the public questions |
| `uv run policy-pilot ask ... --json --trace` | Prediction JSON / show tool calls |
| `uv run policy-pilot serve` | API + UI on :8000 |
| `uv run policy-pilot status` | What is built and applied |

## API

| Method | Path | |
|---|---|---|
| POST | `/ask` | `{"question", "as_of"?}` → `{answer, as_of, citations, reg_refs, refused, tools_used, seconds}` |
| GET | `/documents/{doc_id}?as_of=` | all versions with validity windows and status on that date |
| GET | `/changes` | change events applied, with outcomes |
| POST | `/changes/apply` | apply any new releases |
| GET | `/health` | |

## Configuration

Environment variables (or `.env`): `OPENAI_API_KEY` (required), `ANSWER_MODEL` (gpt-5.5),
`ANSWER_REASONING` (medium), `INGEST_MODEL` (gpt-5.4-mini), `JUDGE_MODEL` (gpt-5.4-mini),
`EMBEDDING_MODEL` (text-embedding-3-small), `USE_LIGHTRAG` (1), `CHALLENGE_DIR`, `STATE_DIR`.

The brief suggests the Claude API. This build uses OpenAI because that was the only key
available. The provider is isolated in `agent.py` (tool loop), `index.py` (LightRAG model
functions) and `ingest/ocr.py`.

## Development

```sh
uv run ruff format . && uv run ruff check . && uv run pytest
```

Tests cover the business-day calendar (Thanksgiving, Juneteenth, Columbus Day, Christmas),
metadata extraction, the PDF table repair, validity windows across the DOP→CPS-SOP
renumbering, pending/retired/deleted states, citation verification, the change feed
(upsert/retire/delete/sha mismatch/idempotency) and the read-only SQL guard. Tests that need
the dataset are skipped when it has not been fetched.

## Status

- Built and tested: ingest of all 364 documents, the version store, the LightRAG index
  (360 versions), retrieval, the agent, citation checking, the change feed (3 releases
  applied), CLI, API, and 29 unit tests.
- Evaluation (2026-12-06): **0.92 correct on all 117 questions before the releases (r0) and
  0.94 after all three (r3)**. The release-dependent questions flip as expected. Quote
  validity is 1.00. See [EVAL_REPORT](submission/EVAL_REPORT.md).
  `submission/predictions.jsonl` holds the 117 r3 answers.
- `docker compose up` verified from a fresh public clone (2026-12-06): data fetched, 364
  versions stored, prebuilt index downloaded, 3 releases applied, healthy in about 3.5
  minutes. Without `OPENAI_API_KEY` the server still starts: UI, `/health`, `/documents` and
  `/changes` work and `/ask` returns 503. With a key, startup also adds any version missing
  from the graph (the 5 release versions) via `policy-pilot index`.

## Deliverables

- [submission/predictions.jsonl](submission/predictions.jsonl): 117 answers after all releases (run r3)
- [submission/eval_runs.md](submission/eval_runs.md): per-run tables and per-question before/after diff
- [submission/ARCHITECTURE.md](submission/ARCHITECTURE.md)
- [submission/EVAL_REPORT.md](submission/EVAL_REPORT.md)
- [submission/changes_applied.md](submission/changes_applied.md)
- [submission/registry_checks.md](submission/registry_checks.md): 88 registry/document discrepancies
- [submission/demo/policypilot-demo.mp4](submission/demo/policypilot-demo.mp4): demo video (6 min), script in [DEMO.md](submission/DEMO.md)
- [docs/plans/](docs/plans/): the plan written before each feature
