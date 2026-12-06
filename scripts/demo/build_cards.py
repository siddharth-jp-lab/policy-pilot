"""Build the demo's static cards from real outputs (server must be running on :8000)."""

import html
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPOSE_LOG = Path(__file__).with_name(
    "compose_fresh_clone.log"
)  # real log, fresh clone, 2026-12-06
CARDS = REPO / "var/demo/cards"
CARDS.mkdir(parents=True, exist_ok=True)

CSS = """
body{margin:0;width:1280px;height:800px;overflow:hidden;font-family:system-ui,sans-serif;background:#0f1420;color:#e6e9ef}
.wrap{padding:44px 56px}
h1{font-size:30px;margin:0 0 6px;color:#fff}h2{font-size:18px;font-weight:500;margin:0 0 22px;color:#9aa4b8}
pre{font:14px/1.45 ui-monospace,Menlo,monospace;background:#0a0d14;border:1px solid #232b3d;border-radius:10px;
padding:18px 20px;margin:0;white-space:pre-wrap;color:#cfd6e4;max-height:600px;overflow:hidden}
.l{opacity:0;transition:opacity .25s}.l.on{opacity:1}
.ok{color:#5fd38d}.hl{color:#ffd166}.dim{color:#6f7a90}
table{border-collapse:collapse;font-size:15px;width:100%}th,td{padding:6px 10px;border-bottom:1px solid #232b3d;text-align:right}
th:first-child,td:first-child{text-align:left}th{color:#9aa4b8;font-weight:500}tr.tot td{font-weight:700;color:#fff}
"""
REVEAL = """<script>
const ls=[...document.querySelectorAll('.l')];let i=0;const step=Math.max(60,Math.min(400,9000/Math.max(1,ls.length)));
const t=setInterval(()=>{if(i>=ls.length){clearInterval(t);return}ls[i++].classList.add('on')},step);
</script>"""


def page(name: str, title: str, sub: str, body: str, reveal: bool = True) -> None:
    doc = (
        f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body>"
        f"<div class='wrap'><h1>{title}</h1><h2>{sub}</h2>{body}</div>{REVEAL if reveal else ''}</body></html>"
    )
    (CARDS / name).write_text(doc)


def lines_pre(lines: list[str], classes=None) -> str:
    out = []
    for ln in lines:
        cls = (classes or (lambda s: ""))(ln)
        out.append(f"<span class='l {cls}'>{html.escape(ln)}</span>")
    return "<pre>" + "\n".join(out) + "</pre>"


def get(path: str):
    with urllib.request.urlopen("http://localhost:8000" + path) as r:
        return json.loads(r.read())


# 1. title
page(
    "title.html",
    "",
    "",
    """
<div style="height:700px;display:flex;flex-direction:column;justify-content:center;align-items:flex-start">
<div style="font-size:64px;font-weight:700;color:#fff">PolicyPilot</div>
<div style="font-size:26px;color:#9aa4b8;margin-top:12px">Reg E / Reg Z dispute rules · any as-of date · verified citations</div>
<div style="font-size:18px;color:#6f7a90;margin-top:40px;line-height:1.8">
364 documents from 5 systems · versions, renumbering, unofficial copies, expiring exceptions<br>
Hybrid BM25 + LightRAG retrieval · date-aware validity windows · change feed · OpenAI Responses API agent</div></div>""",
    reveal=False,
)

# 2. compose log (real fresh-clone run, excerpt)
raw = COMPOSE_LOG.read_text().splitlines()
keep = []
for ln in raw:
    ln = re.sub(r"^policypilot-1\s+\|\s?", "", ln)
    if re.search(
        r"\[policypilot\]|store:|downloading|index installed|: applied|Uvicorn running", ln
    ):
        ln = re.sub(r"; file (overwritten|created) at.*", "", ln)
        ln = re.sub(
            r": excluded from search.*",
            " (hidden from search from that date, kept for history)",
            ln,
        )
        ln = re.sub(r" \(shared-drive/.*?\)", " (shared-drive copy)", ln)
        ln = re.sub(
            r": text and search chu.*|: text a$", ": text and chunks removed, tombstone kept", ln
        )
        keep.append(ln.replace("INFO:     ", ""))
healthy = [ln for ln in raw if ln.startswith("healthy after")]
keep = (
    ["$ docker compose up"]
    + keep
    + ["", "$ curl localhost:8000/health   # " + (healthy[0] if healthy else "")]
)
page(
    "compose.html",
    "docker compose up",
    "log excerpt from a fresh clone of the public repo",
    lines_pre(
        keep,
        lambda s: (
            "ok"
            if ("applied" in s or "healthy" in s or "running" in s)
            else ("hl" if s.startswith("$") else "")
        ),
    ),
)

# 3. versions of CPS-SOP-211 on 2026-11-26
doc = get("/documents/CPS-SOP-211?as_of=2026-11-26")
rows = "".join(
    f"<tr class='l'><td>v{v['version']}</td><td>{v['effective_from'] or ''}</td><td>{v['effective_to'] or '–'}</td>"
    f"<td style='color:{'#ffd166' if v['status_on_as_of'] == 'pending' else ('#5fd38d' if v['status_on_as_of'] == 'in_force' else '#9aa4b8')}'>{v['status_on_as_of']}</td></tr>"
    for v in doc["versions"]
    if not v["copy_of"]
)
page(
    "versions.html",
    "GET /documents/CPS-SOP-211?as_of=2026-11-26",
    "every version, its validity window, and its status on the as-of date",
    f"<table><tr><th>version</th><th>effective from</th><th>effective to</th><th>status on 2026-11-26</th></tr>{rows}</table>"
    "<p class='dim' style='margin-top:20px'>CPS-SOP-211 continues DOP-211 after the 2023 renumbering.</p>",
)

# 4. change events
ev = get("/changes")


def short(d):
    d = re.sub(r"; file (overwritten|created) at.*", "", str(d))
    d = re.sub(r": excluded from search.*", " (hidden from that date)", d)
    d = re.sub(r" \(shared-drive/.*?\)", " (shared-drive copy)", d)
    return re.sub(r": text and search chunks.*", ": text removed, tombstone kept", d)[:84]


lines = [
    f"{e.get('release', '')[:10]:<11} {e.get('event_id', ''):<12} {e.get('action', e.get('op', '')):<7} {e.get('outcome', ''):<8} {short(e.get('detail', ''))}"
    for e in ev
]
page(
    "changes.html",
    "GET /changes",
    "change events applied, idempotent, with outcomes",
    lines_pre(lines, lambda s: "ok" if "applied" in s else ""),
)


# 5. eval summaries
def table(md: Path) -> str:
    out = []
    for ln in md.read_text().splitlines():
        if ln.startswith("| ") and not ln.startswith("|---"):
            cells = [c.strip().strip("*") for c in ln.strip("|").split("|")]
            out.append(cells)
    head, rows = out[0], out[1:]
    keep_cols = [0, 1, 2, 3, 4, 6, 7]
    th = "".join(f"<th>{head[c]}</th>" for c in keep_cols)
    trs = "".join(
        f"<tr class='l{' tot' if r[0] == 'overall' else ''}'>"
        + "".join(f"<td>{r[c]}</td>" for c in keep_cols)
        + "</tr>"
        for r in rows
    )
    return f"<table><tr>{th}</tr>{trs}</table>"


RUN = os.environ.get("EVAL_RUN", "r3")
r3 = REPO / f"var/eval/{RUN}/summary.md"
page(
    "eval.html",
    f"Evaluation: 117 public questions after all releases ({RUN})",
    "uv run policy-pilot eval · LLM judge + citation metrics · full before/after in submission/EVAL_REPORT.md",
    table(r3),
)

# 6. tests
res = subprocess.run(["uv", "run", "pytest", "-q"], cwd=REPO, capture_output=True, text=True)
tl = ["$ uv run pytest -q"] + [ln for ln in res.stdout.splitlines() if ln.strip()][-6:]
page(
    "tests.html",
    "Tests",
    "calendar · metadata · parsers · validity windows · citations · change feed · SQL guard",
    lines_pre(tl, lambda s: "ok" if "passed" in s else ("hl" if s.startswith("$") else "")),
)
print("cards:", sorted(p.name for p in CARDS.iterdir()))

# 7. architecture diagram: the Mermaid system diagram of ARCHITECTURE.md §2, rendered to PNG
# with mermaid-cli at a readable width and panned top to bottom while the narration plays
arch = (REPO / "submission/ARCHITECTURE.md").read_text()
src = re.search(r"```mermaid\n(flowchart.*?)```", arch, re.S).group(1)
(CARDS / "arch.mmd").write_text(src)
(CARDS / "puppeteer.json").write_text('{"args": ["--no-sandbox"]}')
subprocess.run(
    [
        "npx",
        "-y",
        "@mermaid-js/mermaid-cli@11",
        "-p",
        str(CARDS / "puppeteer.json"),
        "-i",
        str(CARDS / "arch.mmd"),
        "-o",
        str(CARDS / "arch.png"),
        "-w",
        "1000",
        "-s",
        "2",
        "-b",
        "white",
    ],
    check=True,
    capture_output=True,
)
PAN_S = 30
(CARDS / "arch.html").write_text(
    "<!doctype html><html><head><meta charset='utf-8'><style>"
    + CSS
    + ".mm{background:#fff;border-radius:10px;height:650px;overflow:hidden;position:relative}"
    "#pan{position:absolute;left:50%;top:0;width:900px;margin-left:-450px}"
    "#pan img{width:900px;display:block}</style></head><body><div class='wrap'>"
    "<h1>Architecture</h1><h2>submission/ARCHITECTURE.md · system diagram (Mermaid)</h2>"
    "<div class='mm'><div id='pan'><img id='im' src='arch.png'></div></div></div>"
    "<script>const im=document.getElementById('im');function go(){const d=im.getBoundingClientRect().height-650;"
    f"setTimeout(()=>{{const p=document.getElementById('pan');p.style.transition='transform {PAN_S}s linear';"
    "p.style.transform='translateY(-'+Math.max(0,d)+'px)'},1500)}if(im.complete)go();else im.onload=go;</script>"
    "</body></html>"
)
print("extra cards ok")
