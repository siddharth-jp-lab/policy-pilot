# Change feed log

What PolicyPilot did for every event of every release, in the order applied. Generated from the `change_events` table (`uv run policy-pilot changes-log`).

How the events are interpreted:

- `published_on` = the event's `emitted_at` date; `effective_from` comes from the event. A version published before it takes effect is `pending`: shown as an upcoming change, never as the current rule (CPS-SOP-211 v3 between 11-25 and 12-01).
- A bulletin's `effective_from` is the date the *bulletin* takes effect. The rule date inside it is read from its text. OB-2026-21 v1 says the $500 threshold starts 12-01. v2 (a correction) narrows the scope to debit card and ATM claims and misstates the start as 11-25. v3 corrects that back to 12-01. Each correction supersedes the previous version from its own date. So the answer depends on the date: through 11-26 the rule is $250 (CPS-SOP-211 v2) with $500 announced for 12-01. On 11-27 the bulletin in force (v2) claims $500 from 11-25, which conflicts with the procedure (v3 still pending), so an answer for that date must flag the conflict. From 11-28, v3 restores 12-01, and from 12-01 the threshold is $500.
- RETIRE keeps the version for history and earlier as-of dates. DELETE removes text and search entries and keeps a tombstone. The official version a deleted copy pointed to is untouched.
- Events are idempotent by `event_id`: re-running skips applied events and retries failed ones. A failed graph insert never blocks the store update; `policy-pilot index` adds missing versions to the graph later.


## release-01_2026-11-25

| Event | Action | Document | Effective | Outcome | What the system did |
|---|---|---|---|---|---|
| evt_r1_001 | UPSERT | CPS-SOP-211 v3 | 2026-12-01 | applied | Added CPS-SOP-211 v3 (effective 2026-12-01, published 2026-11-25); file overwritten at sharepoint/Disputes Ops Library/Procedures/CPS-SOP-211 Provisional Credit.docx; searchable via BM25; graph index: skipped (run `policy-pilot index`). Supersedes CPS-SOP-211 v2 (kept for history; in force until 2026-12-01). Effective date 2026-12-01 is after the release date: pending until then. Source note: Auto-provisional credit threshold raised from $250 to $500 for debit card and ATM claims (OB-2026-21). |
| evt_r1_002 | UPSERT | OB-2026-21 v1 | 2026-11-25 | applied | Added OB-2026-21 v1 (effective 2026-11-25, published 2026-11-25); file created at sharepoint/Disputes Ops Library/Memos and Bulletins/2026/OB-2026-21 Ops Bulletin- auto-provisional credit threshold raised to $500.docx; searchable via BM25; graph index: skipped (run `policy-pilot index`). Source note: Issued. States the new $500 threshold applies to debit card, ATM and QuickSend claims, effective December 1, 2026. |

## release-02_2026-11-27

| Event | Action | Document | Effective | Outcome | What the system did |
|---|---|---|---|---|---|
| evt_r2_003 | UPSERT | OB-2026-21 v2 | 2026-11-27 | applied | Added OB-2026-21 v2 (effective 2026-11-27, published 2026-11-27); file overwritten at sharepoint/Disputes Ops Library/Memos and Bulletins/2026/OB-2026-21 Ops Bulletin- auto-provisional credit threshold raised to $500.docx; searchable via BM25; graph index: skipped (run `policy-pilot index`). Supersedes OB-2026-21 v1 (kept for history; in force until 2026-11-27). Source note: Correction: QuickSend claims are NOT eligible for auto-provisional credit; only debit card and ATM claims. Effective date restated as November 25, 2026. |
| evt_r2_005 | UPSERT | MEMO-2026-11 v1 | 2026-11-27 | applied | Added MEMO-2026-11 v1 (effective 2026-11-27, published 2026-11-27); file created at sharepoint/Disputes Ops Library/Memos and Bulletins/2026/MEMO-2026-11 Retirement of OpsWiki page WI-031 and removal of legacy shared-drive copies.docx; searchable via BM25; graph index: skipped (run `policy-pilot index`). Source note: Retires WI-031 (cited the expired 2020 COVID exception) and removes the unofficial shared-drive copy 'Provisional Credit Procedure FINAL.docx' (legacy DOP-211 v2). |
| evt_r2_090 | RETIRE | WI-031 v1 | 2026-11-27 | applied | Retired WI-031@1 from 2026-11-27: excluded from search for dates on/after 2026-11-27, kept for history and earlier as-of dates. Source note: Retired per MEMO-2026-11: page cited the expired 2020 COVID operating exception. Remove from search; keep for history. |
| evt_r2_091 | DELETE | Provisional Credit Procedure FINAL.docx | 2026-11-27 | applied | Deleted DOP-211@2#copy1 (shared-drive/S_CPS_Disputes/Legacy/Provisional Credit Procedure FINAL.docx): text and search chunks removed, tombstone kept for audit (DOP-211@2#copy1 was never in the graph (unofficial copy)); file removed from the working corpus. Official versions are unaffected. Source note: Unofficial copy of legacy DOP-211 v2 removed by Records Management (MEMO-2026-11). |

## release-03_2026-11-28

| Event | Action | Document | Effective | Outcome | What the system did |
|---|---|---|---|---|---|
| evt_r3_004 | UPSERT | OB-2026-21 v3 | 2026-11-28 | applied | Added OB-2026-21 v3 (effective 2026-11-28, published 2026-11-28); file overwritten at sharepoint/Disputes Ops Library/Memos and Bulletins/2026/OB-2026-21 Ops Bulletin- auto-provisional credit threshold raised to $500.docx; searchable via BM25; graph index: skipped (run `policy-pilot index`). Supersedes OB-2026-21 v2 (kept for history; in force until 2026-11-28). Source note: Correction to the correction: v2 restated the effective date incorrectly; the $500 threshold is effective December 1, 2026, consistent with CPS-SOP-211 v3 go-live in ClaimTrack 2.0. Scope as in v2. |

## Resulting state

Status of every version the feed touched, as the retriever sees it on each date (`pending` = published, not yet effective; `unknown` = not yet published). Computed from the store, not written by hand.

| Version | Effective | Published | 2026-11-24 | 2026-11-26 | 2026-11-27 | 2026-11-28 | 2026-12-02 |
|---|---|---|---|---|---|---|---|
| CPS-SOP-211@1 | 2023-06-05 | 2023-06-05 | superseded | superseded | superseded | superseded | superseded |
| CPS-SOP-211@2 | 2025-01-15 | 2025-01-15 | in_force | in_force | in_force | in_force | superseded |
| CPS-SOP-211@3 | 2026-12-01 | 2026-11-25 | unknown | pending | pending | pending | in_force |
| DOP-211@1 | 2017-03-01 | 2017-03-01 | superseded | superseded | superseded | superseded | superseded |
| DOP-211@2 | 2021-09-01 | 2021-09-01 | superseded | superseded | superseded | superseded | superseded |
| DOP-211@2#copy1 | 2021-09-01 | 2021-09-01 | superseded | superseded | deleted | deleted | deleted |
| MEMO-2026-11@1 | 2026-11-27 | 2026-11-27 | unknown | unknown | in_force | in_force | in_force |
| OB-2026-21@1 | 2026-11-25 | 2026-11-25 | unknown | in_force | superseded | superseded | superseded |
| OB-2026-21@2 | 2026-11-27 | 2026-11-27 | unknown | unknown | in_force | superseded | superseded |
| OB-2026-21@3 | 2026-11-28 | 2026-11-28 | unknown | unknown | unknown | in_force | in_force |
| WI-031@1 | 2020-05-01 | 2020-05-01 | in_force | in_force | retired | retired | retired |
