# Plan 3: Hybrid retrieval with a date filter

**Goal.** Find the right passages even when the wording differs, and never surface a
version that was not in force on the as-of date as if it were.

**Decisions**
- Two retrievers fused with reciprocal-rank fusion:
  1. SQLite FTS5 BM25 over heading-aware chunks (~1,400 chars). Exact IDs, queue names and
     numbers match well here.
  2. LightRAG (mix mode: knowledge graph + vector chunks), built with gpt-5.4-mini
     (extraction) and text-embedding-3-small. Each document is inserted with a header line
     carrying its ID, version, type, source and validity window, so graph entities link back
     to a specific version (`file_path = vid`).
- Filter **after** retrieval, by `Version.status_at(as_of)`: in-force, expired and pending
  versions are returned; everything else is listed separately as
  `also_matched_not_in_force`, so the agent can explain outdated sources.
- Passages are trimmed to the lines that best match the query, which keeps the tool output
  small.

**Risk.** Graph construction costs about 1 hour and some dollars of OpenAI calls. The
index is resumable (`policy-pilot index`) and published as a release asset. The system
degrades to BM25 only if the index is missing (`USE_LIGHTRAG=0`).
