# Feature plans

Each feature started from a written plan, kept here, and was built against it. Each plan
records the goal, the design decision, the risks, and how the feature was verified.
Deviations found during the build are noted at the end of each file.

| # | Feature | Plan |
|---|---|---|
| 1 | Data fetch + parsing of 5 source systems (incl. OCR) | [01-ingest.md](01-ingest.md) |
| 2 | Version store, metadata reconciliation, validity windows | [02-version-store.md](02-version-store.md) |
| 3 | Hybrid retrieval: BM25 + LightRAG graph, date filter | [03-retrieval.md](03-retrieval.md) |
| 4 | Tool-using agent, citation verification | [04-agent.md](04-agent.md) |
| 5 | Change-feed processor | [05-change-feed.md](05-change-feed.md) |
| 6 | Evaluation harness | [06-eval.md](06-eval.md) |
| 7 | API, CLI, Docker | [07-serving.md](07-serving.md) |
