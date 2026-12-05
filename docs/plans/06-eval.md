# Plan 6: Evaluation harness

**Goal.** Measure the system per question type before and after each change release.

- `policy-pilot eval --run NAME` runs all public questions concurrently and writes
  `var/eval/NAME/{predictions.jsonl, details.jsonl, summary.md}`.
- Answer correctness: LLM judge (gpt-5.4-mini) against the reference, 1 / 0.5 / 0.
  Unanswerable questions are scored on the refusal flag only.
- Citations: doc recall, doc+version recall, precision against the reference set, and quote
  validity (the quote really is in the cited version).
- Regulation references: recall with prefix matching (1005.11(c) matches 1005.11(c)(1)).
- Schedule: full run at r0 (no releases), full run after r3. For r1 and r2, the
  change-sensitive questions are re-run (cost control).
