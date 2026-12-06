"""Record the PolicyPilot demo: real UI session + narration -> segments (webm + aiff + timing json).

Usage: uv run --no-project --with playwright python record.py OUTDIR
Needs the server on http://localhost:8000 and system Google Chrome.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
CARDS = Path(__file__).resolve().parents[2] / "var/demo/cards"
BASE = "http://localhost:8000"
VOICE = ["say", "-v", "Samantha", "-r", "172"]
W, H = 1280, 800

SEGMENTS = [
    {
        "kind": "card",
        "card": "title.html",
        "say": "This is PolicyPilot. It answers Regulation E and Regulation Z dispute questions over "
        "Harborline Bank's 364 conflicting documents, for any as-of date, with exact quotes that are checked against the source.",
    },
    {
        "kind": "card",
        "card": "compose.html",
        "say": "One command starts it. docker compose up fetches the challenge data, builds the version store, "
        "downloads the prebuilt LightRAG graph index, applies the three change releases, and serves the API and web UI on port 8000. "
        "This is a real log from a fresh clone.",
    },
    {
        "kind": "card",
        "card": "arch.html",
        "say": "How it works. Ingest parses Word, PDF with OCR, HTML, email, spreadsheets and slides, and takes each version's metadata "
        "from the document itself, because the DMS registry is wrong or missing for many files. Renumbered procedures are joined into one lineage, "
        "and every version gets a validity window. SQLite is the source of truth. LightRAG holds the knowledge graph and vectors, one document per version. "
        "The retriever fuses keyword search with the graph, then filters by each version's status on the as-of date. "
        "The agent runs a budgeted tool loop, and a citation checker verifies every quote before an answer goes out.",
    },
    {
        "kind": "ask",
        "as_of": "2026-11-23",
        "q": "What is Harborline's internal target for deciding and posting provisional credit on a Regulation E claim?",
        "say": "A plain fact, as of November 23, 2026. The agent searches, reads the procedure in force on that date, "
        "and every quote shown is verified in code against that exact document version.",
    },
    {
        "kind": "ask",
        "as_of": "2019-06-15",
        "q": "What is Harborline's internal target for deciding and posting provisional credit on a Regulation E claim?",
        "say": "Now the same question, as of June 2019. A different procedure version was in force then, under its old number, "
        "so the answer changes and cites the older version.",
    },
    {
        "kind": "ask",
        "as_of": "2020-11-16",
        "q": "What was the internal provisional credit decision target in November 2020?",
        "say": "November 2020 is different again: a temporary COVID exception was in force, with its own expiry date. "
        "Temporary exceptions carry their own end dates, so they stop applying automatically.",
    },
    {
        "kind": "ask",
        "as_of": "2026-11-26",
        "q": "What is the auto-provisional credit threshold for debit card claims?",
        "say": "The change feed. Release one published a new version of the provisional credit procedure on November 25, "
        "effective December 1. Asked on November 26, the new version is still pending, so the answer is the current threshold.",
    },
    {
        "kind": "ask",
        "as_of": "2026-12-02",
        "q": "What is the auto-provisional credit threshold for debit card claims?",
        "say": "Asked on December 2, the new version is in force, and the threshold has doubled.",
    },
    {
        "kind": "card",
        "card": "versions.html",
        "say": "The documents endpoint shows why: every version with its validity window and its status on the as-of date. "
        "Version 3 is pending on November 26.",
    },
    {
        "kind": "card",
        "card": "changes.html",
        "say": "Every change event is recorded with its outcome: new versions, a retired work instruction, "
        "and a deleted shared-drive copy, which keeps a tombstone for history.",
    },
    {
        "kind": "ask",
        "as_of": "2026-11-23",
        "q": "The Deadline Cheat Sheet on OpsWiki says customers have 60 days from the transaction date to report an error. Is that right?",
        "say": "A conflict. A wiki cheat sheet gives a different rule. PolicyPilot identifies the outdated source "
        "and answers from the governing documents.",
    },
    {
        "kind": "ask",
        "as_of": "2026-11-23",
        "q": "I found 'Provisional Credit Procedure FINAL.docx' on the shared drive. Is it the current procedure?",
        "say": "Unofficial copies. Stray files on the shared drive are never treated as governing. "
        "The answer points to the controlled procedure in the Disputes Ops Library, with short, verified quotes.",
    },
    {
        "kind": "ask",
        "as_of": "2026-11-23",
        "q": "Which audit report led to the 7-business-day internal provisional credit target, and when did it take effect?",
        "say": "A multi-hop question: from an internal audit finding, to the memo that responded to it, to the new target and its effective date.",
    },
    {
        "kind": "ask",
        "as_of": "2026-11-25",
        "q": "A customer reports an unauthorized debit card purchase in writing on Wednesday, November 25, 2026. By when must provisional credit be given if the investigation is not finished?",
        "say": "A deadline. Dates are computed by a business-day tool on the Federal Reserve holiday calendar, never by the model, "
        "so Thanksgiving is skipped.",
    },
    {
        "kind": "ask",
        "as_of": "2026-11-23",
        "q": "Was provisional credit on case HL-2021-005253 posted within the Regulation E deadline?",
        "say": "Case data. The agent looks the case up in the case database with read-only SQL, "
        "then counts business days between the case dates.",
    },
    {
        "kind": "ask",
        "as_of": "2026-11-23",
        "q": "What chargeback win-rate target has Harborline set for 2027?",
        "say": "And when the documents don't cover something, it says so instead of guessing.",
    },
    {
        "kind": "card",
        "card": "eval.html",
        "say": "The evaluation runs all 117 public questions before the releases and after each one. "
        "These are the measured scores, per question type, with an LLM judge and citation metrics.",
    },
    {
        "kind": "card",
        "card": "tests.html",
        "say": "The unit tests cover the business-day calendar, validity windows, citation checking and the change feed. "
        "The code, the architecture, the evaluation report and the change log are in the repository. Thanks for watching.",
    },
]


def narrate(i: int, text: str) -> float:
    aiff = OUT / f"seg{i:02d}.aiff"
    subprocess.run([*VOICE, "-o", str(aiff), text], check=True)
    dur = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(aiff)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return float(dur)


def main() -> None:
    timings = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        only = {int(x) for x in os.environ.get("SEGS", "").split(",") if x}
        old = {t["i"]: t for t in json.loads((OUT / "timings.json").read_text())} if only else {}
        for i, seg in enumerate(SEGMENTS):
            if only and i not in only:
                timings.append(old[i])
                continue
            dur = narrate(i, seg["say"])
            vdir = OUT / f"v{i:02d}"
            ctx = browser.new_context(
                viewport={"width": W, "height": H},
                record_video_dir=str(vdir),
                record_video_size={"width": W, "height": H},
            )
            page = ctx.new_page()
            t0 = time.monotonic()
            info = {"i": i, "kind": seg["kind"], "narration": dur}
            if seg["kind"] == "card":
                page.goto((CARDS / seg["card"]).as_uri())
                page.wait_for_timeout(int((dur + 1.2) * 1000))
            else:
                page.goto(BASE + "/")
                page.wait_for_timeout(600)
                page.fill("#d", seg["as_of"])
                page.click("#q")
                page.type("#q", seg["q"], delay=18)
                page.wait_for_timeout(400)
                page.click("#b")
                info["t_submit"] = time.monotonic() - t0
                page.wait_for_selector(".ans, p.ref", timeout=240_000)
                info["t_done"] = time.monotonic() - t0
                page.wait_for_timeout(300)
                # scroll through long answers slowly so citations are visible
                height = page.evaluate("document.body.scrollHeight")
                hold = max(9.0, dur - info["t_submit"] + 2.0)
                steps = max(1, int(hold / 1.5))
                for k in range(steps):
                    y = int((height - H) * (k + 1) / steps) if height > H else 0
                    page.evaluate(f"window.scrollTo({{top:{y},behavior:'smooth'}})")
                    page.wait_for_timeout(1500)
                info["answer_text"] = page.inner_text("#out")
            info["t_end"] = time.monotonic() - t0
            ctx.close()
            info["video"] = str(next(vdir.glob("*.webm")))
            timings.append(info)
            print(json.dumps({k: v for k, v in info.items() if k != "answer_text"}), flush=True)
        browser.close()
    (OUT / "timings.json").write_text(json.dumps(timings, indent=2))


if __name__ == "__main__":
    main()
