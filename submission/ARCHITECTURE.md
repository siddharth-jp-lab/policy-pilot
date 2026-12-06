# PolicyPilot: architecture

## 1. The problem in one paragraph

The rules live in 364 files across five systems: SharePoint (.docx/.pdf, some scanned), the
OpsWiki (.html), mailboxes (.eml), a shared drive full of stale copies, and spreadsheets and
decks. Each document has several versions. Procedures were renumbered (DOP-2xx → CPS-SOP-2xx,
2023-06-05). Temporary exceptions expire, emails and bulletins override procedures for a
while, and the DMS registry is wrong for about 25% of files. A change feed keeps publishing
new versions, some effective in the future. A correct answer needs the **right version for
the date**, the **right authority** when sources conflict, **exact date arithmetic** and
**quotes that really exist**. PolicyPilot is built around those four needs, not around the
public questions.

## 2. System diagram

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

## 3. Sequence diagrams

### 3a. Answering a question

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant API as FastAPI /ask
    participant A as PolicyPilot.ask (agent.py)
    participant LLM as OpenAI Responses API
    participant R as Retriever (retrieval.py)
    participant S as SQLite (FTS5 + versions)
    participant G as LightRAG
    participant T as Tools (calendar, cases.db, regulations)
    participant C as CitationChecker

    U->>API: POST /ask {question, as_of}
    API->>A: ask(question, as_of)
    loop up to 12 steps (budget: 7 searches, 18 tool calls)
        A->>LLM: responses.create(instructions, tools, previous_response_id)
        LLM-->>A: function_call(s)
        alt search_documents
            A->>R: search(query, as_of)
            par keyword arm
                R->>S: FTS5 / BM25 query
                S-->>R: chunks
            and graph arm
                R->>G: aquery_data(mode=mix)
                G-->>R: entities, relations, chunks
            end
            R->>R: RRF fusion, then status_at(as_of) per version
            R-->>A: in-force / expired / pending hits + hidden matches
        else read_document / list_versions / related_documents
            A->>S: versions, windows, edges
            S-->>A: text and status on as_of
        else compute_deadline / elapsed_days / lookup_case / regulation_text
            A->>T: call
            T-->>A: dates, case rows, regulation text
        else budget exhausted
            A-->>LLM: error: research budget exhausted, submit now
        end
        A-->>LLM: function_call_output
    end
    LLM-->>A: submit_answer {answer, citations, reg_refs, refused}
    A->>C: verify(citations, as_of)
    alt quote problems and attempts < 3
        C-->>A: problems (not found, wrong version, too long)
        A-->>LLM: feedback, resubmit
        LLM-->>A: submit_answer (fixed)
        A->>C: verify again
    end
    C-->>A: checked citations (verbatim quotes)
    A->>C: expand(checked, as_of)
    C-->>A: + in-force documents with the same sentence
    A-->>API: AgentResult
    API-->>U: {answer, as_of, citations, reg_refs, refused, tools_used, seconds}
```

### 3b. Applying a change release

```mermaid
sequenceDiagram
    autonumber
    participant CLI as apply-changes (CLI / entrypoint)
    participant CH as changes.apply_release
    participant FS as var/corpus (working copy)
    participant S as SQLite store
    participant G as LightRAG

    CLI->>CH: apply_release(release)
    CH->>S: kv releases_applied, change_events
    loop each event, in emitted_at order
        opt event already applied
            CH-->>CLI: skipped (already applied)
        end
        alt UPSERT
            CH->>CH: verify sha256 of the shipped file
            CH->>FS: copy to target_path
            CH->>S: insert_row(version: published_on = emitted_at, effective_from from event)
            CH->>S: add supersedes edge
            CH->>S: compute_windows()
            opt graph enabled
                CH->>G: delete(vid) then insert_versions([vid])
                Note over CH,G: a graph failure does not undo the store change,<br/>"policy-pilot index" catches up later
            end
        else RETIRE
            CH->>S: retired_on = effective, retires edge
            Note over S: hidden from search from that date,<br/>kept for earlier as-of dates
        else DELETE
            CH->>S: deleted_on, text = NULL, chunks removed (tombstone kept)
            CH->>S: deletes edge
            CH->>FS: remove the file
            opt indexed in the graph
                CH->>G: delete(vid)
            end
        end
        CH->>S: record_event(outcome, detail)
    end
    CH->>S: mark release applied
    CH-->>CLI: results per event
```

### 3c. `docker compose up`

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Reviewer
    participant DC as docker compose
    participant EP as docker-entrypoint.sh
    participant GH as GitHub
    participant PP as policy-pilot CLI
    participant OA as OpenAI

    Dev->>DC: docker compose up
    DC->>EP: start container (volumes: data, var, cache)
    opt data/challenge missing
        EP->>GH: scripts/fetch_data.sh (sparse clone)
    end
    opt var/policypilot.sqlite missing
        EP->>PP: ingest --no-graph (parse, metadata, windows, FTS5)
    end
    opt var/lightrag missing
        alt INDEX_MODE=download (default)
            EP->>GH: scripts/fetch_index.sh (release index-v1)
        else INDEX_MODE=build
            EP->>PP: index
            PP->>OA: extraction + embeddings
        else off
            Note over EP: BM25 only (USE_LIGHTRAG=0)
        end
    end
    EP->>PP: apply-changes (graph updates only when OPENAI_API_KEY is set)
    opt OPENAI_API_KEY set and graph on
        EP->>PP: index (adds versions missing from the graph)
        PP->>OA: extraction + embeddings for new versions only
    end
    EP->>PP: serve (uvicorn :8000)
    Dev->>PP: GET /health, open the UI
```

### 3d. Evaluation run

```mermaid
sequenceDiagram
    autonumber
    participant CLI as policy-pilot eval
    participant E as run_eval (evaluation.py)
    participant P as details.partial.jsonl
    participant A as PolicyPilot.ask
    participant J as Judge (gpt-5.4-mini)

    CLI->>E: run_eval(run, questions, concurrency)
    E->>P: load rows answered earlier (resume)
    par each question, bounded by a semaphore
        alt answered before
            opt only the judge failed
                E->>J: grade(question, answer)
            end
        else new or errored
            E->>A: ask(question, as_of)
            A-->>E: prediction
            alt reference is unanswerable
                E->>E: correct = refused ? 1 : 0
            else
                E->>J: grade(question, answer)
                J-->>E: 1 / 0.5 / 0 + reason
            end
            E->>E: score_citations (doc, doc+version, precision, quote valid, reg refs)
            E->>P: append row
        end
    end
    E->>E: summarize per qtype
    E-->>CLI: predictions.jsonl, details.jsonl, summary.md
```

## 4. Components

| Component | File | Responsibility |
|---|---|---|
| Fetch | `scripts/fetch_data.sh` | Sparse clone of `data/ changes/ eval/` from the dataset repo; data is never committed |
| Parsers | `ingest/parsers.py`, `ingest/ocr.py` | Faithful text with pipe tables and list numbers. Scanned PDFs use vision OCR (cached by sha256 in `cache/ocr/`, committed), with tesseract as fallback. Page headers/footers are stripped and table rows split across pages are re-joined |
| Metadata | `ingest/metadata.py` | IDs, versions, dates from control tables, wiki headers, "Version N — Effective …" lines, email headers, filenames; doc-type and authority rank |
| Corpus build | `ingest/corpus.py` | Registry cross-check, lineage families, copy detection, validity windows, reference edges, chunking |
| Store | `store.py` | SQLite schema and `Version.status_at(as_of)` |
| Graph index | `index.py` | LightRAG with gpt-5.4-mini extraction, text-embedding-3-small, domain entity types; resumable build |
| Retrieval | `retrieval.py` | BM25 + LightRAG fused with RRF; status filter; passage trimming; graph facts per hit |
| Agent | `agent.py` | System prompt (as-of rules, authority order, refusal rule), tools, budgeted Responses API loop |
| Citations | `citations.py` | Quote verification and repair, version correction, expansion |
| Tools | `tools/calendar.py`, `tools/cases.py`, `tools/regulations.py` | Business days (Fed holidays), case DB (read-only, derived values), regulation text by date (local versions, eCFR fallback) |
| Change feed | `changes.py` | Apply releases, record events, write `changes_applied.md` |
| Eval | `evaluation.py` | LLM-judged correctness, citation and regulation-reference metrics per qtype |
| Serving | `api.py`, `cli.py`, `Dockerfile`, `docker-compose.yml` | API + UI, CLI, one-command start |

## 5. Graph schema

There are two graphs, each used for what it is good at.

**Document graph (SQLite `edges`, deterministic).** Nodes are document versions
(`DOC@version`). Edges:

| kind | from → to | source |
|---|---|---|
| `supersedes` | new version → older version (same family, incl. DOP→CPS-SOP) | windows, change events |
| `replaces` | CPS-SOP-xxx → DOP-xxx | "Replaces" metadata |
| `copy_of` | unofficial copy → official version | path/title rules + text similarity |
| `references` | version → document it cites | ID mentions in the text |
| `retires` / `deletes` | change event → version | change feed |

The agent reaches it through `list_versions` and `related_documents`.

Example: the provisional-credit lineage after all three releases (real edges from the store):

```mermaid
flowchart LR
    D1["DOP-211 v1<br/>2017-03-01 → 2021-09-01"]
    D2["DOP-211 v2<br/>2021-09-01 → 2023-06-05"]
    C1["CPS-SOP-211 v1<br/>2023-06-05 → 2025-01-15"]
    C2["CPS-SOP-211 v2<br/>2025-01-15 → 2026-12-01"]
    C3["CPS-SOP-211 v3<br/>from 2026-12-01 (release-01)"]
    CP["Shared drive:<br/>Provisional Credit Procedure FINAL.docx"]
    WI["WI-031 v1<br/>retired 2026-11-27"]
    MEMO["MEMO-2026-11 v1<br/>(release-02)"]
    R1(("evt_r2_090"))
    R2(("evt_r2_091"))

    D2 -- supersedes --> D1
    C1 -- supersedes --> D2
    C2 -- supersedes --> C1
    C3 -- supersedes --> C2
    C1 & C2 & C3 -. replaces .-> DOP["DOP-211 (family)"]
    CP -- copy_of --> D2
    WI -- references --> DOP
    MEMO -- references --> WI
    R1 -- retires --> WI
    R2 -- deletes --> CP
```


**Knowledge graph (LightRAG, LLM-extracted).** Entity types: Document, Regulation,
Requirement, Role, Team, System, Product, Finding, Event. Relations are free-text with
keywords, extracted per chunk. Every entity and relation keeps `file_path = vid` of the
version it came from, so graph facts can be filtered by date like passages. The graph is
there for links that lexical search can miss: paraphrased questions, and chains like "audit
finding → memo → new target → effective date" when the documents don't name each other.
Whether it pays for itself on this corpus is still being measured; see the pending
ablation in EVAL_REPORT §5.

## 6. Versions, dates and conflicts

1. **Metadata comes from the document, not the registry.** The registry is used to fill
   gaps and is checked against the document. All disagreements (version, effective date,
   status, missing rows, wrong IDs) are written to `registry_checks`; see
   `uv run policy-pilot registry-report`.
2. **Families.** `DOP-211` and `CPS-SOP-211` are one lineage, so the renumbering does not
   create two rules in force at once.
3. **Windows.** Within a family, a version is in force from its effective date until the next
   official version takes effect. Temporary exceptions carry their own `expires_on`.
   Shared-drive strays and "(copy)"/"(from wiki)" files are `copy_of` the official version.
   They inherit its window and are never authoritative.
4. **Lifecycle on a date:** `unknown` (not yet published) → `pending` (published, effective
   later) → `in_force` → `superseded` / `expired` / `retired` / `deleted`. Search returns
   in-force, expired and pending versions (pending is labelled as upcoming). Everything else
   is listed separately so the agent can say "the wiki page you saw is the 2018 version,
   superseded in 2021".

   ```mermaid
   stateDiagram-v2
       [*] --> unknown
       unknown --> pending: published, effective date still ahead
       unknown --> in_force: published and effective
       pending --> in_force: effective date reached
       in_force --> superseded: next official version takes effect
       in_force --> expired: expires_on passed (temporary exceptions)
       in_force --> retired: RETIRE event (retired_on)
       in_force --> deleted: DELETE event (tombstone)
       superseded --> deleted: DELETE event
       superseded --> [*]
       expired --> [*]
       retired --> [*]
       deleted --> [*]
   ```
5. **Conflicts.** The regulation is the floor. Then policy > procedure > a dated
   bulletin/memo that explicitly changes a procedure (from its effective date until the
   procedure is updated or the change expires) > reference tables > job aids, wiki, FAQ,
   scripts, training > email. The prompt carries this order, and citation expansion ranks
   documents by it.
6. **Arithmetic.** Business days use the Federal Reserve calendar
   (`us_federal_holidays.csv`, `federal_reserve_closed`). Calendar-day limits do not roll
   unless the rule says so. Case dates come from SQL, and the derived values (business days
   to provisional credit, new-account test, statement-to-notice days) are computed in code.
7. **Change feed.** `published_on = emitted_at`, `effective_from` comes from the event. So
   CPS-SOP-211 v3 (published 11-25, effective 12-01) is *pending* on 11-26 and *in force*
   on 12-02. RETIRE hides from that date and keeps history. DELETE removes text, chunks and
   graph entries and keeps a tombstone. Events are idempotent by `event_id`.

## 7. Citations

The model proposes `{doc_id, version, quote}`. The checker then:

1. finds the quote in that version (normalised for case, whitespace, curly quotes, dashes and
   markdown marks) and returns the **original** substring;
2. if the quote is not there, looks in the other versions of the same document and corrects
   the version;
3. otherwise repairs the quote to the closest line if similarity ≥ 0.8;
4. otherwise drops it and asks the model to fix and resubmit (up to 3 attempts).

Quotes over 400 characters, such as a whole control table, go back to the model with a request
for the one sentence or table row that states the fact; if it still sends one, the checker cuts it
at a line or sentence boundary, which keeps it verbatim. The checker keeps at most one citation per document version. It then adds up to 3 other
in-force documents that contain the same sentence, because procedures repeat policy
sentences word for word.

## 8. What was tried and dropped

| Tried | Why dropped / changed |
|---|---|
| Tesseract OCR for the 7 scanned PDFs | Multi-column tables came out scrambled, so quotes could not be matched. Replaced by vision OCR with a pipe-table prompt, cached and committed; tesseract remains the offline fallback |
| PyMuPDF plain text for PDF tables | Ligatures and cell order were garbled. Now reads cells via `get_textbox` and re-joins rows split across pages |
| Trusting the DMS registry for versions and dates | About 25% of rows are wrong or missing. Now the document's own metadata wins and every discrepancy is recorded |
| Title-line IDs everywhere | Committee minutes mention other documents in their titles, e.g. "CPS-SOP-210" got attached to CCC-MIN. Title-line IDs are now used only when the filename has none |
| Chat Completions tool loop | gpt-5.5 rejects function tools with reasoning on that endpoint. Moved to the Responses API (`previous_response_id`) |
| LightRAG as the only retriever | Weak on exact IDs, queue names and amounts, and it has no notion of validity dates. Kept as one arm of a hybrid with BM25, with the date filter applied after retrieval. Observed on spot checks; the full ablation is pending (EVAL_REPORT §5) |
| Filtering documents before retrieval | Hid the outdated sources that conflict questions ask about. Now filter after retrieval and report the hidden matches separately |
| Unbounded agent research | Unanswerable questions used 15+ searches and 600k tokens. Now a code-enforced budget (7 searches, 18 tool calls) plus "three empty searches → refuse" |
| LightRAG gleaning and reasoning during extraction | Doubled ingest time for little gain on this corpus. Now gleaning 0 and reasoning `none` for extraction |
| Several quotes per document | Inflated citation lists and lowered precision. Now one quote per document version, plus same-sentence expansion |
