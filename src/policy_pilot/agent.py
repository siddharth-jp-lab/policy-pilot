"""The PolicyPilot agent: plan -> retrieve -> call tools -> check -> cited answer.

An OpenAI tool-calling loop. The model never computes dates or reads the
case database "in its head": deadline maths and SQL go through tools. The
answer is submitted through ``submit_answer``; citations are verified against
the store before they are accepted (see :mod:`policy_pilot.citations`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from policy_pilot.citations import CitationChecker
from policy_pilot.config import get_settings
from policy_pilot.index import GraphIndex
from policy_pilot.retrieval import Retriever
from policy_pilot.store import Store
from policy_pilot.tools import calendar as cal
from policy_pilot.tools import cases, regulations

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are PolicyPilot, the assistant for Harborline Bank's Card & Payment Disputes team. You answer
questions about Regulation E / Regulation Z dispute handling and Harborline's internal documents,
for a specific AS-OF DATE, with exact citations. Analysts and auditors rely on you; a confident
wrong answer is the worst outcome.

How to work
1. Search before answering. Use a few focused searches (different wordings, document IDs, key
   terms) and read the most relevant documents with read_document(focus=...) to get exact
   sentences. Be economical: usually 2-4 searches and 1-3 reads are enough; never more than 8
   searches in total.
2. Answer for the as-of date. Tools already filter to documents in force on that date (plus
   "pending" versions: published but not yet effective - mention them as upcoming changes, never
   as the current rule). A version
   that was superseded, retired, deleted, not yet effective ("pending") or not yet published on the
   as-of date must not be used as the current rule. Use include_history=true or list_versions only
   to explain history or to diagnose an outdated source the user mentions. Search results list
   other matches under also_matched_not_in_force; "published_after_as_of" ones did not exist yet.
   Never use them for the rule in force, but if the question is about a specific document or
   event itself (e.g. "which memo retired X?") and only such a document answers it, read it
   (read_document with its version) and answer, stating its date.
3. Resolve conflicts explicitly. When sources disagree, decide which one governs on the as-of date
   and say why. Order of authority: the regulation is the floor (internal rules may be stricter,
   never looser); then Board policy (POL) > procedure (CPS-SOP, formerly DOP) > ops bulletin / memo
   (a dated bulletin or memo that explicitly changes a procedure governs from its effective date
   until the procedure is updated or the change expires) > reference tables > job aids, work
   instructions, FAQs, call scripts, training > email (emails can record decisions/exceptions but
   do not override policy unless they cite an approved exception). Unofficial shared-drive copies
   and superseded wiki pages are never authoritative even if still linked. Temporary exceptions
   apply only within their stated window.
4. Use tools for facts you could get wrong: compute_deadline / elapsed_days for every business-day
   or calendar-day calculation (holidays matter), lookup_case and query_case_database for anything
   about specific cases or data, regulation_text for Reg E / Reg Z wording on a date.
5. For case questions, check the case data against the rule in force on the case's relevant date
   (e.g. notice date): new-account status (transfer within 30 days after the first deposit) gives
   20 business days and 90 days; point-of-sale and foreign-initiated transfers get 90 days.
   Verify the database flags against the underlying dates rather than trusting them blindly.
6. If the documents do not cover the question, say so: call submit_answer with refused=true and a
   one-sentence explanation of what is missing. Do not guess, and do not answer a different
   question. Asking about a product, vendor, target or code that appears nowhere in the documents
   is a sign the answer is not covered. If three differently worded searches find nothing that
   addresses the question, refuse.
   Do not stretch general rules to a product, account type or topic that no document addresses
   (say, student loans or securities trades): "there is no specific policy, so the general rule
   applies" is a guess, not an answer. Refuse instead. If the only thing the documents say is
   that the topic is outside their scope, that is also a refusal; mention the scope limit in the
   one-sentence explanation.

Answer format (submit_answer)
- answer: answer exactly what was asked. The first sentence is the direct answer (a date, number,
  yes/no, name, document) in the words of the governing document; then one to three sentences
  of justification naming the governing document and version, and, for conflicts or as-of
  questions, which source is outdated and why. Do not lead with side details. Under 110 words.
- citations: 1-4 citations, at most one per document (the sentence that states the rule). Each
  quote must be copied character-for-character from a tool result
  (one or two sentences or a single table row, no ellipses, no paraphrase), with the doc_id and the
  version number shown in that result. Cite the versions in force on the as-of date; cite an
  outdated version only when the question is about that version.
- reg_refs: Regulation citations the answer relies on, like "12 CFR 1005.11(c)(1)".
- If submit_answer reports citation problems, fix them (re-read the document) and submit again.
"""


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


TOOLS = [
    _tool(
        "search_documents",
        "Hybrid search (knowledge graph + vector + keyword) over all Harborline documents. "
        "Returns versions in force on the as-of date with matching passages; also lists matches "
        "that are not in force (superseded/retired/pending) by ID.",
        {
            "query": {"type": "string"},
            "include_history": {
                "type": "boolean",
                "description": "Also return superseded/retired/pending versions (for history or "
                "to diagnose an outdated source).",
            },
            "doc_types": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": [
                        "policy",
                        "procedure",
                        "ops_bulletin",
                        "memo",
                        "job_aid",
                        "work_instruction",
                        "faq",
                        "letter_template",
                        "call_script",
                        "training",
                        "customer_agreement",
                        "audit_report",
                        "committee_minutes",
                        "email",
                        "reference_table",
                        "unofficial_copy",
                        "wiki_page",
                    ],
                },
                "description": "Optional filter.",
            },
        },
        ["query"],
    ),
    _tool(
        "read_document",
        "Read a document version: metadata, lifecycle status on the as-of date, and the passages "
        "most relevant to `focus` (or the beginning). Omit version to get the version in force on "
        "the as-of date.",
        {
            "doc_id": {"type": "string"},
            "version": {"type": "integer"},
            "focus": {"type": "string", "description": "What to look for in the document."},
        },
        ["doc_id"],
    ),
    _tool(
        "list_versions",
        "All versions of a document (and its renumbered predecessor, e.g. DOP-211 -> CPS-SOP-211) "
        "with effective windows, status on the as-of date, and change events (retire/delete).",
        {"doc_id": {"type": "string"}},
        ["doc_id"],
    ),
    _tool(
        "related_documents",
        "Graph neighbours of a document: documents it references, documents that reference it, "
        "supersession and copy links. Use for multi-hop questions (audit -> memo -> procedure).",
        {"doc_id": {"type": "string"}},
        ["doc_id"],
    ),
    _tool(
        "compute_deadline",
        "Deadline = start date + N business days or calendar days, using the Federal Reserve "
        "holiday calendar. Business days are counted after the start date.",
        {
            "start_date": {"type": "string", "description": "YYYY-MM-DD"},
            "amount": {"type": "integer"},
            "unit": {"type": "string", "enum": ["business_days", "calendar_days"]},
            "roll_forward": {
                "type": "boolean",
                "description": "Move a calendar-day result that lands on a weekend/holiday to the "
                "next business day (only if a document requires it).",
            },
        },
        ["start_date", "amount", "unit"],
    ),
    _tool(
        "elapsed_days",
        "Calendar days and business days between two dates (business days counted after start).",
        {"start_date": {"type": "string"}, "end_date": {"type": "string"}},
        ["start_date", "end_date"],
    ),
    _tool(
        "lookup_case",
        "Full record of one dispute case (HL-YYYY-NNNNNN): case row, account, transaction, events, "
        "letters, chargebacks and derived timing facts (business days to provisional credit, "
        "new-account test, statement dates).",
        {"case_id": {"type": "string"}},
        ["case_id"],
    ),
    _tool(
        "query_case_database",
        "Run one read-only SQL SELECT on the disputes case database (SQLite). Tables: customers, "
        "accounts, cards, statements, transactions, dispute_cases, case_events, chargebacks, "
        "letters, analysts, holidays. Max 50 rows returned.",
        {"sql": {"type": "string"}},
        ["sql"],
    ),
    _tool(
        "regulation_text",
        "Text of a Regulation E / Z / CC provision as in force on a date (default: the as-of date).",
        {
            "citation": {"type": "string", "description": "e.g. '12 CFR 1005.11(c)(2)'"},
            "on_date": {"type": "string", "description": "YYYY-MM-DD (optional)"},
        },
        ["citation"],
    ),
    _tool(
        "official_interpretation",
        "CFPB official interpretation (Supplement I commentary) for a Reg E or Reg Z section.",
        {"section": {"type": "string", "description": "e.g. '1005.11' or '1026.13'"}},
        ["section"],
    ),
    _tool(
        "submit_answer",
        "Submit the final answer. Citations are verified; problems are reported back.",
        {
            "answer": {"type": "string"},
            "citations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "doc_id": {"type": "string"},
                        "version": {"type": "integer"},
                        "quote": {"type": "string"},
                    },
                    "required": ["doc_id", "version", "quote"],
                    "additionalProperties": False,
                },
            },
            "reg_refs": {"type": "array", "items": {"type": "string"}},
            "refused": {"type": "boolean"},
        },
        ["answer", "citations", "reg_refs", "refused"],
    ),
]


@dataclass
class AgentResult:
    question: str
    as_of: str
    answer: str
    citations: list[dict]
    reg_refs: list[str]
    refused: bool
    trace: list[dict] = field(default_factory=list)
    citation_notes: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0

    def prediction(self, qid: str | None = None) -> dict:
        out = {
            "answer": self.answer,
            "as_of": self.as_of,
            "citations": self.citations,
            "reg_refs": self.reg_refs,
            "refused": self.refused,
        }
        return {"id": qid, **out} if qid else out


class MissingAPIKeyError(RuntimeError):
    """Raised when a question needs the LLM but OPENAI_API_KEY is not set."""


class PolicyPilot:
    """Long-lived service object: one store, one index, one OpenAI client."""

    def __init__(self, store: Store | None = None, use_graph: bool | None = None) -> None:
        s = get_settings()
        self.settings = s
        self.store = store or Store()
        use_graph = s.use_lightrag if use_graph is None else use_graph
        self.index = GraphIndex() if use_graph else None
        self.retriever = Retriever(self.store, self.index)
        self.checker = CitationChecker(self.store)
        self._client = None

    @property
    def client(self):
        """Created on first use, so the store, documents and change feed work without a key."""
        if self._client is None:
            if not os.environ.get("OPENAI_API_KEY"):
                raise MissingAPIKeyError(
                    "OPENAI_API_KEY is not set; add it to .env to ask questions"
                )
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(max_retries=4, timeout=180)
        return self._client

    async def close(self) -> None:
        if self.index is not None:
            await self.index.close()

    # ------------------------------------------------------------ tools
    def _version_in_force(self, doc_id: str, as_of: date):
        versions = [v for v in self.store.find(doc_id) if not v.copy_of]
        if not versions:
            return None
        live = [v for v in versions if v.status_at(as_of) in ("in_force", "expired")]
        if live:
            return max(live, key=lambda v: v.version)
        known = [v for v in versions if v.status_at(as_of) != "unknown"]
        return max(known or versions, key=lambda v: v.version)

    def _family_versions(self, doc_id: str):
        v0 = self.store.find(doc_id)
        family = v0[0].family if v0 else doc_id
        return [v for v in self.store.family(family) if not v.copy_of] or v0

    async def call_tool(self, name: str, args: dict, as_of: date) -> Any:
        if name == "search_documents":
            return await self.retriever.search(
                args["query"],
                as_of,
                include_history=bool(args.get("include_history")),
                doc_types=args.get("doc_types") or None,
            )
        if name == "read_document":
            doc_id = args["doc_id"].strip()
            v = None
            if args.get("version") is not None:
                found = [x for x in self.store.find(doc_id, int(args["version"])) if not x.copy_of]
                v = found[0] if found else None
            if v is None:
                v = self._version_in_force(doc_id, as_of)
            if v is None:
                return {"error": f"no document {doc_id}"}
            full = self.store.get(v.vid)
            text = full.text or ""
            body = (
                text
                if len(text) <= 6000
                else "\n...\n".join(self.retriever.passages_in(v.vid, args.get("focus"), k=5))
            )
            return {
                "doc_id": v.doc_id,
                "version": v.version,
                "title": v.title,
                "doc_type": v.doc_type,
                "source": v.source_system,
                "path": v.path,
                "status_on_as_of": v.status_at(as_of),
                "effective_from": v.effective_from,
                "effective_to": v.effective_to,
                "owner": v.owner,
                "copy_of": v.copy_of,
                "retired_on": v.retired_on,
                "deleted_on": v.deleted_on,
                "text" if len(text) <= 6000 else "relevant_passages": body,
            }
        if name == "list_versions":
            versions = self._family_versions(args["doc_id"].strip())
            ids = sorted({v.doc_id for v in versions})
            evs = (
                self.store.conn.execute(
                    "SELECT event_id, action, doc_id, version, effective_from, outcome "
                    f"FROM change_events WHERE doc_id IN ({','.join('?' * len(ids))})",
                    ids,
                ).fetchall()
                if versions
                else []
            )
            return {
                "as_of": as_of.isoformat(),
                "versions": [
                    {
                        "doc_id": v.doc_id,
                        "version": v.version,
                        "title": v.title,
                        "path": v.path,
                        "effective_from": v.effective_from,
                        "effective_to": v.effective_to,
                        "published_on": v.published_on,
                        "registry_status": v.registry_status,
                        "retired_on": v.retired_on,
                        "deleted_on": v.deleted_on,
                        "status_on_as_of": v.status_at(as_of),
                    }
                    for v in versions
                ],
                "change_events": [dict(e) for e in evs],
            }
        if name == "related_documents":
            doc_id = args["doc_id"].strip()
            vids = [v.vid for v in self.store.find(doc_id)]
            rows = []
            for node in vids + [doc_id]:
                rows.extend(self.store.edges_for(node))
            out, seen = [], set()
            for r in rows:
                key = (r["src"], r["dst"], r["kind"])
                if key in seen:
                    continue
                seen.add(key)
                other = r["dst"] if r["src"] in vids or r["src"] == doc_id else r["src"]
                ov = self.store.get(other) or (self.store.find(other) or [None])[-1]
                direction = "outgoing" if r["src"] in vids or r["src"] == doc_id else "incoming"
                out.append(
                    {
                        "kind": r["kind"],
                        "direction": direction,
                        "other": other,
                        "other_title": ov.title if ov else None,
                        "other_effective_from": ov.effective_from if ov else None,
                        "other_status_on_as_of": ov.status_at(as_of) if ov else None,
                    }
                )
            out.sort(
                key=lambda x: (
                    x["kind"] != "supersedes",
                    x["direction"],
                    x["other_effective_from"] or "",
                )
            )
            return {"doc_id": doc_id, "edges": out[:60]}
        if name == "compute_deadline":
            return cal.deadline(
                date.fromisoformat(args["start_date"]),
                int(args["amount"]),
                args["unit"],
                bool(args.get("roll_forward")),
            )
        if name == "elapsed_days":
            return cal.elapsed(
                date.fromisoformat(args["start_date"]), date.fromisoformat(args["end_date"])
            )
        if name == "lookup_case":
            return cases.case_lookup(args["case_id"])
        if name == "query_case_database":
            return cases.run_sql(args["sql"])
        if name == "regulation_text":
            d = date.fromisoformat(args["on_date"]) if args.get("on_date") else as_of
            return regulations.regulation_text(args["citation"], d)
        if name == "official_interpretation":
            return regulations.official_interpretation(args["section"], as_of)
        return {"error": f"unknown tool {name}"}

    # ------------------------------------------------------------ loop
    async def ask(
        self,
        question: str,
        as_of: date | None = None,
        max_steps: int = 12,
        max_searches: int = 7,
        max_tool_calls: int = 18,
    ) -> AgentResult:
        """Run the tool loop on the OpenAI Responses API (reasoning + function tools)."""
        as_of = as_of or date.today()
        t0 = time.time()
        tools = [
            {
                "type": "function",
                "name": t["function"]["name"],
                "description": t["function"]["description"],
                "parameters": t["function"]["parameters"],
                "strict": False,
            }
            for t in TOOLS
        ]
        pending: list[dict] = [
            {
                "role": "user",
                "content": f"As-of date: {as_of.isoformat()} ({as_of:%A}).\nQuestion: {question}",
            }
        ]
        previous_id: str | None = None
        trace: list[dict] = []
        usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
        submitted: dict | None = None
        accepted = False
        notes: list[str] = []
        attempts = 0
        for step in range(max_steps):
            if step == max_steps - 2:
                pending.append(
                    {
                        "role": "user",
                        "content": "You are out of research steps. Call submit_answer now.",
                    }
                )
            resp = await self.client.responses.create(
                model=self.settings.answer_model,
                instructions=SYSTEM_PROMPT,
                input=pending,
                tools=tools,
                previous_response_id=previous_id,
                reasoning={"effort": self.settings_reasoning()},
            )
            previous_id = resp.id
            usage["calls"] += 1
            if resp.usage:
                usage["input_tokens"] += resp.usage.input_tokens or 0
                usage["output_tokens"] += resp.usage.output_tokens or 0
            calls = [item for item in resp.output if item.type == "function_call"]
            pending = []
            if not calls:
                pending.append({"role": "user", "content": "Use submit_answer to give the answer."})
                continue
            for call in calls:
                name = call.name
                try:
                    args = json.loads(call.arguments or "{}")
                except json.JSONDecodeError:
                    out: Any = {"error": "invalid JSON arguments"}
                    pending.append(
                        {
                            "type": "function_call_output",
                            "call_id": call.call_id,
                            "output": json.dumps(out),
                        }
                    )
                    continue
                if name == "submit_answer":
                    attempts += 1
                    checked, problems = self.checker.verify(args.get("citations", []), as_of)
                    submitted = {**args, "_checked": checked}
                    refused = bool(args.get("refused"))
                    if problems and attempts < 3 and not refused:
                        notes.extend(problems)
                        out = {
                            "status": "citation problems - fix and resubmit",
                            "problems": problems,
                            "accepted": [c.to_dict() for c in checked],
                        }
                    else:
                        notes.extend(problems)
                        out = {"status": "accepted"}
                        accepted = True
                elif len(trace) >= max_tool_calls or (
                    name == "search_documents"
                    and sum(t["tool"] == "search_documents" for t in trace) >= max_searches
                ):
                    out = {
                        "error": "research budget exhausted: submit your answer now, or "
                        "refuse if the documents found do not answer the question"
                    }
                else:
                    trace.append({"tool": name, "args": args})
                    try:
                        out = await self.call_tool(name, args, as_of)
                    except Exception as exc:  # report tool errors to the model
                        log.exception("tool %s failed", name)
                        out = {"error": f"{type(exc).__name__}: {exc}"}
                pending.append(
                    {
                        "type": "function_call_output",
                        "call_id": call.call_id,
                        "output": json.dumps(out, default=str)[:24000],
                    }
                )
            if accepted:
                break
        if submitted is None:
            return AgentResult(
                question,
                as_of.isoformat(),
                "I could not reach a supported answer within the step limit.",
                [],
                [],
                True,
                trace,
                notes,
                usage,
                round(time.time() - t0, 1),
            )
        checked = submitted["_checked"]
        refused = bool(submitted.get("refused"))
        if not refused:
            checked = self.checker.expand(checked, as_of)
        return AgentResult(
            question=question,
            as_of=as_of.isoformat(),
            answer=submitted.get("answer", "").strip(),
            citations=[] if refused else [c.to_dict() for c in checked],
            reg_refs=[] if refused else list(dict.fromkeys(submitted.get("reg_refs") or [])),
            refused=refused,
            trace=trace,
            citation_notes=notes,
            usage=usage,
            seconds=round(time.time() - t0, 1),
        )

    def settings_reasoning(self) -> str:
        import os

        return os.getenv("ANSWER_REASONING", "medium")


def ask_sync(question: str, as_of: date | None = None) -> AgentResult:
    async def run() -> AgentResult:
        pilot = PolicyPilot()
        try:
            return await pilot.ask(question, as_of)
        finally:
            await pilot.close()

    return asyncio.run(run())
