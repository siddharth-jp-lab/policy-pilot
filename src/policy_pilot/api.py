"""HTTP API + a one-page web UI.

POST /ask             {"question": "...", "as_of": "YYYY-MM-DD"?}  -> cited answer
GET  /documents/{id}  versions of a document with windows and status
GET  /changes         change events applied so far
POST /changes/apply   apply pending change releases
GET  /health
GET  /                minimal web UI (question + as-of date)
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date

import openai
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from policy_pilot.agent import MissingAPIKeyError, PolicyPilot

_state: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    _state["pilot"] = PolicyPilot()
    yield
    await _state["pilot"].close()


app = FastAPI(title="PolicyPilot", version="0.1.0", lifespan=lifespan)


class AskRequest(BaseModel):
    question: str = Field(min_length=3)
    as_of: date | None = Field(default=None, description="Defaults to today.")


class Citation(BaseModel):
    doc_id: str
    version: int
    quote: str


class AskResponse(BaseModel):
    answer: str
    as_of: str
    citations: list[Citation]
    reg_refs: list[str]
    refused: bool
    tools_used: list[str]
    seconds: float


@app.get("/health")
def health() -> dict:
    pilot: PolicyPilot = _state["pilot"]
    n = pilot.store.conn.execute("SELECT count(*) FROM versions").fetchone()[0]
    return {
        "status": "ok",
        "versions": n,
        "graph": pilot.index is not None,
        "releases_applied": pilot.store.get_kv("releases_applied", "[]"),
    }


@app.post("/ask", response_model=AskResponse)
async def ask(req: AskRequest) -> AskResponse:
    pilot: PolicyPilot = _state["pilot"]
    try:
        res = await pilot.ask(req.question, req.as_of)
    except openai.APIStatusError as exc:  # quota, auth, model errors from the LLM provider
        raise HTTPException(503, f"LLM provider error ({exc.status_code}): {exc.message}") from exc
    except MissingAPIKeyError as exc:
        raise HTTPException(503, str(exc)) from exc
    except openai.APIConnectionError as exc:
        raise HTTPException(503, "LLM provider unreachable") from exc
    return AskResponse(
        answer=res.answer,
        as_of=res.as_of,
        citations=res.citations,
        reg_refs=res.reg_refs,
        refused=res.refused,
        tools_used=[t["tool"] for t in res.trace],
        seconds=res.seconds,
    )


@app.get("/documents/{doc_id}")
def document(doc_id: str, as_of: date | None = None) -> dict:
    pilot: PolicyPilot = _state["pilot"]
    as_of = as_of or date.today()
    versions = pilot.store.find(doc_id)
    if not versions:
        raise HTTPException(404, f"unknown document {doc_id}")
    return {
        "doc_id": doc_id,
        "as_of": as_of.isoformat(),
        "versions": [
            {
                "version": v.version,
                "title": v.title,
                "path": v.path,
                "copy_of": v.copy_of,
                "effective_from": v.effective_from,
                "effective_to": v.effective_to,
                "retired_on": v.retired_on,
                "deleted_on": v.deleted_on,
                "status_on_as_of": v.status_at(as_of),
            }
            for v in versions
        ],
    }


@app.get("/changes")
def changes() -> list[dict]:
    pilot: PolicyPilot = _state["pilot"]
    return [dict(r) for r in pilot.store.events()]


@app.post("/changes/apply")
async def apply_changes() -> list[dict]:
    from policy_pilot.changes import apply_all

    pilot: PolicyPilot = _state["pilot"]
    res = await apply_all(pilot.store, pilot.index)
    return [{k: r.get(k) for k in ("event_id", "outcome", "detail")} for r in res]


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>PolicyPilot</title>
<style>
body{font:15px/1.5 system-ui,sans-serif;max-width:860px;margin:32px auto;padding:0 16px;color:#1d2433}
h1{font-size:22px;margin:0 0 4px}p.sub{color:#5b6475;margin:0 0 20px}
form{display:flex;gap:8px;flex-wrap:wrap}textarea{flex:1 1 100%;min-height:70px;padding:10px;font:inherit;border:1px solid #c9ced8;border-radius:6px}
input[type=date]{padding:8px;border:1px solid #c9ced8;border-radius:6px;font:inherit}
button{padding:8px 18px;border:0;border-radius:6px;background:#1f5eff;color:#fff;font:inherit;cursor:pointer}
button:disabled{opacity:.5}.ans{margin-top:22px;padding:16px;border:1px solid #e1e5ec;border-radius:8px;white-space:pre-wrap}
.cit{margin:8px 0;padding:8px 10px;background:#f6f8fb;border-left:3px solid #1f5eff;font-size:14px}
.meta{color:#5b6475;font-size:13px;margin-top:10px}.ref{color:#b42318;font-weight:600}
</style></head><body>
<h1>PolicyPilot</h1><p class="sub">Reg E / Reg Z dispute rules at Harborline Bank, for any date, with citations.</p>
<form id="f"><textarea id="q" placeholder="e.g. What is the auto-provisional credit threshold for debit card claims?"></textarea>
<label>As of <input type="date" id="d"></label><button id="b">Ask</button></form>
<div id="out"></div>
<script>
const d=document.getElementById('d');d.value=new Date().toISOString().slice(0,10);
document.getElementById('f').onsubmit=async e=>{e.preventDefault();const b=document.getElementById('b');
b.disabled=true;const out=document.getElementById('out');out.innerHTML='<p class="meta">Researching…</p>';
try{const r=await fetch('/ask',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({question:document.getElementById('q').value,as_of:d.value||null})});
const j=await r.json();if(!r.ok)throw new Error(JSON.stringify(j));
const esc=s=>s.replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
out.innerHTML='<div class="ans">'+(j.refused?'<span class="ref">Not covered by the documents. </span>':'')+esc(j.answer)+
j.citations.map(c=>'<div class="cit"><b>'+esc(c.doc_id)+' v'+c.version+'</b> — “'+esc(c.quote)+'”</div>').join('')+
(j.reg_refs.length?'<div class="meta">Regulation: '+esc(j.reg_refs.join(', '))+'</div>':'')+
'<div class="meta">As of '+j.as_of+' · '+j.seconds+' s · tools: '+esc(j.tools_used.join(', '))+'</div></div>';}
catch(err){out.innerHTML='<p class="ref">Error: '+err.message+'</p>'}b.disabled=false;};
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return PAGE
