# PolicyPilot

**Date-aware, cited answers on bank dispute rules.** Ask any question about Harborline Bank's
Reg E / Reg Z dispute procedures *as of any date* and get a short answer, the governing
document and version, exact quotes (verified in code against the source text), and the
regulation references. When the documents don't cover something, it says so.

![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688)
![LightRAG](https://img.shields.io/badge/graph-LightRAG-6f42c1)
![Docker](https://img.shields.io/badge/run-docker%20compose%20up-2496ED)
![Eval](https://img.shields.io/badge/eval-0.94%20on%20117%20questions-success)
![Quotes](https://img.shields.io/badge/quote%20validity-100%25-success)

## Demo

[![PolicyPilot demo: click to watch the 6-minute video](submission/demo/preview.gif)](submission/demo/policypilot-demo.mp4)

▶ **[Watch the 6-minute demo](submission/demo/policypilot-demo.mp4)** (recorded against the
live system): one-command start, the same question on three dates, a change release taking
effect, a conflicting wiki page, an unofficial shared-drive copy, a multi-hop audit question,
a holiday-aware deadline, a case-database check, and a "not covered" answer.
[1-minute-45 highlight clip](submission/demo/policypilot-clip.mp4).

## Why this is hard

The corpus is messy on purpose: **364 documents from 5 systems** (SharePoint, an OpsWiki,
mailboxes, a shared drive, spreadsheets and decks), each with several versions. Procedures were
renumbered (DOP-2xx → CPS-SOP-2xx), temporary exceptions expire, bulletins override
procedures for a while, the DMS registry is wrong in places, and a change feed keeps
publishing new versions, some effective in the future. A correct answer needs:

| Need | How PolicyPilot handles it |
|---|---|
| The right version for the date | Validity windows per document family. Every version has a status on the as-of date: pending, in force, superseded, expired, retired or deleted |
| The right authority when sources conflict | The regulation is the floor, then policy > procedure > dated bulletin > reference > job aid / wiki / email. Outdated sources are named, not used |
| Exact date arithmetic | A business-day calculator on the Federal Reserve holiday calendar. The model never counts days itself |
| Quotes that really exist | Every quote is checked against the cited version and corrected, repaired or dropped before the answer goes out |
| Live changes | UPSERT / RETIRE / DELETE events applied without a rebuild, idempotent, with a log |

## Architecture

```mermaid
flowchart TB
    subgraph OFFLINE["Ingest (offline)"]
        direction LR
        DATA["data/challenge<br/>(scripts/fetch_data.sh)"] --> P["Parsers<br/>docx · pdf + vision OCR · html<br/>eml · xlsx · pptx"]
        P --> M["Metadata from the document<br/>control table · wiki header · Date:"]
        M --> RC["DMS registry cross-check<br/>(document wins)"]
        RC --> L["Lineage families + copies<br/>DOP-211 ≡ CPS-SOP-211"]
        L --> W["Validity windows<br/>per family"]
    end

    subgraph FEEDS["Change feed"]
        direction LR
        FEED["changes/release-*/events.jsonl"] --> CF["Processor<br/>UPSERT · RETIRE · DELETE<br/>idempotent by event_id"]
    end

    subgraph STORES["Stores"]
        direction LR
        DB[("SQLite — source of truth<br/>versions (windows, published, retired, deleted, copy_of)<br/>chunks + FTS5 · edges · change_events · registry_checks")]
        KG[("LightRAG — graph + vectors<br/>one doc per version, id = DOC@version<br/>Document · Regulation · Requirement · Role · Team<br/>System · Product · Finding · Event")]
        DB -- "index (gpt-5.4-mini + embeddings)" --> KG
    end

    subgraph SERVE["Answering"]
        direction LR
        IF["CLI · FastAPI · Web UI<br/>(docker compose)"] -- "question + as_of" --> AG["Agent<br/>OpenAI Responses API, gpt-5.5<br/>budgeted tool loop"]
        AG -- search_documents --> RT["Retriever<br/>BM25 ⊕ LightRAG (RRF)<br/>→ status_at(as_of) filter"]
        RT -- "hits + hidden matches" --> AG
        AG <--> TL["Tools<br/>read_document · list_versions · related_documents<br/>compute_deadline · elapsed_days (Fed calendar)<br/>lookup_case · query_case_database (read-only SQL)<br/>regulation_text · official_interpretation"]
        AG -- submit_answer --> CC["CitationChecker<br/>verify · correct version<br/>repair · drop · expand"]
        CC -- "problems: retry (≤ 3)" --> AG
        CC -- "verified" --> OUT["answer · as_of · citations<br/>reg_refs · refused"]
    end

    W --> DB
    CF --> DB
    CF -- "delete + insert per version" --> KG
    DB --> RT
    KG --> RT
    DB --> TL
```

Sequence diagrams for answering a question, applying a change release, startup and the
eval run, plus the graph schema and the version lifecycle, are in
**[submission/ARCHITECTURE.md](submission/ARCHITECTURE.md)**.

## Results

All 117 public questions, scored by an LLM judge, before and after the change releases
([full report](submission/EVAL_REPORT.md)):

| Run | State | Correct | Refusal OK | Citation doc recall | Quote valid |
|---|---|---|---|---|---|
| r0 | before any release | 0.92 | 0.97 | 0.80 | 1.00 |
| r3 | after all 3 releases | **0.94** | 0.97 | 0.80 | 1.00 |

The questions that depend on a release flip exactly when it lands. On Nov 26 the debit-card
threshold stays at $250, because the new procedure is published but still pending. On Dec 2
it is $500. "Which document retired WI-031?" is answered once release-02 publishes the memo.

## Quick start (Docker)

```sh
cp .env.example .env          # put your OPENAI_API_KEY in it
docker compose up             # fetch data → build store → download index → apply releases → serve :8000
```

Open **http://localhost:8000** for the UI, or call the API:

```sh
curl -s localhost:8000/ask -H 'content-type: application/json' \
  -d '{"question": "What is the auto-provisional credit threshold for debit card claims?", "as_of": "2026-12-02"}'
```

```json
{
  "answer": "The auto-provisional credit threshold is $500 or less for eligible debit card claims. CPS-SOP-211 version 3 is the governing procedure in force as of December 2, 2026, effective December 1, 2026; it implemented OB-2026-21 and replaced the prior $250 threshold.",
  "as_of": "2026-12-02",
  "citations": [
    {"doc_id": "CPS-SOP-211", "version": 3,
     "quote": "Debit card and ATM claims of $500 or less are automatically provisionally credited by ClaimTrack 2.0 on the first business day after the claim is opened."},
    {"doc_id": "OB-2026-21", "version": 3, "quote": "Debit card and ATM claims of $500 or less are automatically provisionally credited by ClaimTrack 2.0 on the first business day after the claim is opened."}
  ],
  "reg_refs": [],
  "refused": false
}
```

The first start takes about 3.5 minutes. It fetches the dataset and builds the version
store, then downloads the prebuilt LightRAG index (`INDEX_MODE=download`, the default). Set
`INDEX_MODE=build` to build the graph yourself (about 35 minutes of gpt-5.4-mini calls), or
`INDEX_MODE=off` for keyword-only retrieval. `APPLY_RELEASES=none` starts at the pre-release
state. All state lives in `./var`, so restarts take seconds. Without a key the server still
starts (UI, documents and change log work) and `/ask` returns 503.

## Local (uv)

```sh
uv sync
scripts/fetch_data.sh                        # fetch the dataset (data/ changes/ eval/)
uv run policy-pilot ingest                   # ONE command to ingest (store + graph)
uv run policy-pilot ask "Which queue gets elder-exploitation fraud referrals?" --as-of 2026-11-23
```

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

Environment variables (or `.env`): `OPENAI_API_KEY` (required to ask), `ANSWER_MODEL`
(gpt-5.5), `ANSWER_REASONING` (medium), `INGEST_MODEL` (gpt-5.4-mini), `JUDGE_MODEL`
(gpt-5.4-mini), `EMBEDDING_MODEL` (text-embedding-3-small), `USE_LIGHTRAG` (1),
`CHALLENGE_DIR`, `STATE_DIR`.

The LLM provider is OpenAI. It is isolated in `agent.py` (tool loop), `index.py` (LightRAG
model functions) and `ingest/ocr.py`, so it can be swapped.

## Project layout

```
src/policy_pilot/
  ingest/        parsers (docx/pdf+OCR/html/eml/xlsx/pptx), metadata, corpus build, validity windows
  store.py       SQLite source of truth: versions, chunks + FTS5, edges, change_events, registry_checks
  index.py       LightRAG graph index (one document per version, id = DOC@version)
  retrieval.py   BM25 + LightRAG fused with RRF, filtered by status on the as-of date
  agent.py       OpenAI Responses API tool loop with a research budget
  citations.py   quote verification, version correction, repair, expansion
  changes.py     change-feed processor (UPSERT / RETIRE / DELETE)
  evaluation.py  eval harness: LLM judge + citation metrics, resumable
  tools/         business-day calendar, case database (read-only SQL), regulation text
  api.py, cli.py FastAPI + web UI, typer CLI
scripts/         fetch_data, fetch_index, docker entrypoint, eval suite, demo video generator
docs/plans/      the plan written before each feature
```

## Development

```sh
uv run ruff format . && uv run ruff check . && uv run pytest
```

30 tests cover the business-day calendar (Thanksgiving, Juneteenth, Columbus Day, Christmas),
metadata extraction, the PDF table repair, validity windows across the DOP→CPS-SOP
renumbering, pending/retired/deleted states, citation verification and quote trimming, the
change feed (upsert/retire/delete/sha mismatch/idempotency) and the read-only SQL guard.
Tests that need the dataset are skipped when it has not been fetched.

## Documents

| | |
|---|---|
| [ARCHITECTURE.md](submission/ARCHITECTURE.md) | System and sequence diagrams, graph schema, version handling, what was tried and dropped |
| [EVAL_REPORT.md](submission/EVAL_REPORT.md) | Scores per question type before and after each release, five failures analysed |
| [eval_runs.md](submission/eval_runs.md) | Per-run tables and the per-question before/after diff |
| [predictions.jsonl](submission/predictions.jsonl) | 117 answers after all releases |
| [changes_applied.md](submission/changes_applied.md) | What the system did for each change event |
| [registry_checks.md](submission/registry_checks.md) | 88 DMS registry vs document discrepancies |
| [Demo video](submission/demo/policypilot-demo.mp4) | 6 minutes, script in [DEMO.md](submission/DEMO.md) |

The dataset is synthetic and is fetched from
[fnusatvik07/p1-policypilot](https://github.com/fnusatvik07/p1-policypilot) by
`scripts/fetch_data.sh`; it is never committed here.
