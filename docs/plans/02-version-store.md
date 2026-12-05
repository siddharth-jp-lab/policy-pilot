# Plan 2: Version store and validity windows

**Goal.** For any date, know which version of each document was in force, and why.

**Decisions**
- SQLite (`var/policypilot.sqlite`). Tables: `versions` (one row per document version,
  incl. text), `chunks` + FTS5 (BM25), `edges` (supersedes / replaces / copy_of / references /
  retires / deletes), `change_events`, `registry_checks`, `kv`.
- Metadata comes from the document itself (control tables, wiki headers, "Version N —
  Effective" lines, email Date), cross-checked with the DMS registry. **The document wins.**
  Every disagreement is written to `registry_checks`
  (`uv run policy-pilot registry-report`).
- doc_id precedence: change event > in-document ID > filename > title line > registry.
- Lineage families: `DOP-NNN` and `CPS-SOP-NNN` are one family (renumbered 2023-06-05).
  `XLS-ESC-v4` folds into `XLS-ESC`.
- Windows: within a family, each official version is in force from its effective date until
  the next official version's effective date. Unofficial copies (shared drive, "(from wiki)",
  "(copy)") never end an official window and inherit the window of what they copy.
- Lifecycle on a date: `unknown` (not yet published), `pending` (published, not yet
  effective), `in_force`, `superseded`, `expired` (own end date, e.g. a temporary COVID
  exception), `retired`, `deleted`.

**Verification.** Unit tests (`tests/test_store_lifecycle.py`) plus spot checks:
DOP-211 v1 2017-03-01→2021-09-01, v2→2023-06-05; CPS-SOP-211 v1→2025-01-15, v2 current;
MEMO-2020-04 expires 2021-06-30.
