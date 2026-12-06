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

## 2. Diagram

```
                     ┌──────────────────────────── ingest (offline) ────────────────────────────┐
 data/challenge ───► │ parsers: docx · pdf(+vision OCR, cached) · html · eml · xlsx · pptx       │
 (fetch_data.sh)     │   └► metadata from the document (control table / wiki header / Date:)    │
                     │       ⇄ DMS registry cross-check ──► registry_checks (document wins)      │
                     │   └► lineage families (DOP-211 ≡ CPS-SOP-211), unofficial copies          │
                     │   └► validity windows per family ──────────────┐                          │
                     └────────────────────────────────────────────────┼──────────────────────────┘
                                                                      ▼
   ┌──────────────── SQLite  var/policypilot.sqlite  (source of truth) ────────────────┐
   │ versions(vid, doc_id, version, family, type, effective_from/to, published_on,     │
   │          expires_on, retired_on, deleted_on, copy_of, text …)                     │
   │ chunks + chunks_fts (FTS5/BM25) · edges · change_events · registry_checks · kv    │
   └───────────────▲───────────────────────────────────────────────▲──────────────────┘
                   │                                               │
   change feed ────┘ (UPSERT / RETIRE / DELETE, idempotent)        │
   changes/release-*/events.jsonl ──► also updates ─┐              │
                                                    ▼              │
   ┌──────── LightRAG  var/lightrag (graph + vectors) ────────┐    │
   │ one LightRAG doc per version, id = "CPS-SOP-211@2",      │    │
   │ header line carries ID/version/type/window               │    │
   │ entities: Document, Regulation, Requirement, Role, Team, │    │
   │ System, Product, Finding, Event                          │    │
   └───────────────▲──────────────────────────────────────────┘    │
                   │                                               │
              ┌────┴───────── Retriever ────────────┐              │
              │ BM25 ⊕ LightRAG mix (RRF fusion)    │──────────────┘
              │ → status_at(as_of) filter           │
              └────▲────────────────────────────────┘
                   │
 question ──► Agent (OpenAI Responses API, gpt-5.5, tool loop, budgeted)
 + as_of        tools: search_documents · read_document · list_versions · related_documents
                       compute_deadline · elapsed_days (Fed calendar)
                       lookup_case · query_case_database (read-only SQL on cases.db)
                       regulation_text · official_interpretation (Reg E/Z text by date)
                       submit_answer ─► CitationChecker (verify → correct → repair → drop)
                                        → expand with same-sentence in-force documents
                   │
                   ▼
 {answer, as_of, citations[{doc_id, version, quote}], reg_refs, refused}
   via CLI (typer) · FastAPI (/ask, /documents, /changes) · web UI · docker compose
```

## 3. Components

| Component | File | Responsibility |
|---|---|---|
| Fetch | `scripts/fetch_data.sh` | Sparse clone of `data/ changes/ eval/` from the challenge repo; data is never committed |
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

## 4. Graph schema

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

**Knowledge graph (LightRAG, LLM-extracted).** Entity types: Document, Regulation,
Requirement, Role, Team, System, Product, Finding, Event. Relations are free-text with
keywords, extracted per chunk. Every entity and relation keeps `file_path = vid` of the
version it came from, so graph facts can be filtered by date like passages. The graph is
there for links that lexical search can miss: paraphrased questions, and chains like "audit
finding → memo → new target → effective date" when the documents don't name each other.
Whether it pays for itself on this corpus is still being measured; see the pending
ablation in EVAL_REPORT §5.

## 5. Versions, dates and conflicts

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

## 6. Citations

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

## 7. What was tried and dropped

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
