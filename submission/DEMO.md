# Demo video script (about 5 minutes)

The video is generated from the real system by `scripts/demo/make_video.sh`. That script
records the web UI answering live questions (headless Chrome via Playwright), adds cards built
from real outputs (the fresh-clone `docker compose up` log, `/documents`, `/changes`, the eval
summary and `pytest`), narrates with macOS `say`, and writes
`submission/demo/policypilot-demo.mp4`, about 7 minutes long. The wait for each answer is
trimmed in the edit; the UI still shows the real time each answer took.

**Video:** [submission/demo/policypilot-demo.mp4](demo/policypilot-demo.mp4) (7 min 21 s,
natural-voice narration (OpenAI TTS), subtitles burned in, captions also in [policypilot-demo.srt](demo/policypilot-demo.srt);
recorded 2026-12-06 against the live system after all three releases). A 2-minute highlight
clip for social posts is at [submission/demo/policypilot-clip.mp4](demo/policypilot-clip.mp4).
To regenerate: `uv run policy-pilot serve &` then `scripts/demo/make_video.sh`.

The outline below is what the video covers. The questions and card narration are in
`scripts/demo/record.py`; the narration for each answer is in `scripts/demo/narration.json`.

1. **Start (30 s).** `cp .env.example .env` (add the key), then `docker compose up`. Point out
   the log lines: data fetched, 364 versions stored, index downloaded, releases 01–03 applied,
   server on :8000.
2. **A plain fact (30 s).** In the UI (http://localhost:8000), as of 2026-11-23: *"What is
   Harborline's internal target for deciding and posting provisional credit on a Regulation E
   claim?"* → the 7th business day, citing CPS-SOP-211 v2 with exact quotes.
3. **Time travel (45 s).** The same question as of 2019-06-15 → the 10th business day
   (DOP-211 v1). As of 2020-11-16 → the 15th business day under the temporary COVID
   exception, valid until June 30, 2021.
4. **The change feed (60 s).** *"What is the auto-provisional credit threshold for debit card
   claims?"* as of 2026-11-26 → $250: CPS-SOP-211 v3 was published on 11-25 but is pending
   until 12-01. As of 2026-12-02 → $500. Then show `GET /documents/CPS-SOP-211?as_of=2026-11-26`
   (v3 `pending`) and `submission/changes_applied.md`, including the OB-2026-21
   correction-of-a-correction and the deleted shared-drive copy.
5. **A conflict (45 s).** *"The Deadline Cheat Sheet on OpsWiki says 60 days from the
   transaction date. Is that right?"* → No. That is JA-114 v1, superseded in 2021; the rule is
   60 days after the statement.
6. **A deadline (30 s).** *"A customer reports an unauthorized debit card purchase in writing
   on Wednesday, November 25, 2026. By when must provisional credit be given?"* → Thursday,
   December 10, 2026 (Thanksgiving skipped), computed by the calendar tool.
7. **Case data (30 s).** *"Was provisional credit on case HL-2021-005253 posted within the
   Regulation E deadline?"* → No, 13 business days. The trace shows `lookup_case`.
8. **Refusal (15 s).** *"What chargeback win-rate target has Harborline set for 2027?"* → not
   covered, no guess.
9. **Engineering (30 s).** `uv run pytest`, `uv run policy-pilot eval --ids Q048,Q049`, and the
   eval report table.
