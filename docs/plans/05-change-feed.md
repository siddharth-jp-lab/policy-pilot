# Plan 5: Change feed

**Goal.** Apply `changes/release-*/events.jsonl` in order, idempotently, keeping history.

| Action | What happens |
|---|---|
| UPSERT | sha256 check → copy to `target_path` in the working corpus (`var/corpus`) → parse → new version row with `published_on = emitted_at` and `effective_from` from the event (may be in the future) → `supersedes` edge → recompute windows → insert into LightRAG. The superseded version is kept. |
| RETIRE | `retired_on = effective_from`; hidden from search from that date, still readable for history. |
| DELETE | `deleted_on`; text, chunks and graph entries removed; the file is deleted from the working corpus; a tombstone row is kept for audit. |

- Each event is recorded in `change_events` with the outcome and a human-readable detail.
  Re-runs skip applied events and retry failed ones.
- `pending` makes "published but not yet effective" explicit. At 2026-11-26, CPS-SOP-211 v3
  (published 11-25, effective 12-01) is pending, so the $250 rule still applies.
- `policy-pilot changes-log` writes `submission/changes_applied.md`.

**Verification.** `tests/test_changes.py` (synthetic release: upsert / retire / delete /
sha mismatch / idempotency) and probe questions Q048 / Q049 / Q071 before and after.
