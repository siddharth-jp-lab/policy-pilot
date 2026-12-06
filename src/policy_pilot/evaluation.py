"""Evaluation harness for the public question set.

Scores per question:

* ``correct``      - answer judged against the reference (LLM judge, 0 / 0.5 / 1);
                     unanswerable questions are scored by the refusal flag alone.
* ``refusal_ok``   - refused exactly when the reference is unanswerable.
* ``cit_doc_recall``    - share of reference documents cited (doc_id match).
* ``cit_docver_recall`` - share of reference (doc_id, version) pairs cited.
* ``cit_precision``     - share of our cited (doc_id, version) pairs that appear in the reference.
* ``quote_valid``       - share of our quotes found verbatim (normalised) in the cited version.
* ``reg_recall``        - share of reference regulation refs we gave.

Results are written per run under ``var/eval/<run>/`` (predictions + details)
and summarised in Markdown.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import defaultdict
from datetime import date
from pathlib import Path

from policy_pilot.agent import PolicyPilot
from policy_pilot.citations import normalize
from policy_pilot.config import get_settings

log = logging.getLogger(__name__)

JUDGE_PROMPT = """You grade answers from a bank-policy assistant against a reference answer.
Question: {question}
As-of date: {as_of}
Reference answer: {reference}
Assistant answer: {answer}

Grade only the substance needed to answer the question (dates, numbers, names, yes/no,
which document/rule governs). Extra correct detail is fine. A contradiction of the reference's
key fact is wrong. Reply with JSON: {{"score": 1 | 0.5 | 0, "reason": "<one sentence>"}}.
1 = key facts match; 0.5 = partially right or missing a required element; 0 = wrong or not answered."""


def load_questions(path: Path | None = None) -> list[dict]:
    path = path or get_settings().eval_questions
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


CHANGE_CUTOFF = "2026-11-25"  # first release date


def change_sensitive(q: dict) -> bool:
    """Questions whose answer can move with a change release."""
    return "change_feed" in (q.get("requires") or []) or q["as_of"] >= CHANGE_CUTOFF


def _reg_norm(ref: str) -> str:
    ref = ref.replace("§", "").replace("12 CFR", "").replace(" ", "").lower()
    return ref


def _is_unanswerable(q: dict) -> bool:
    return q.get("qtype") == "unanswerable" or not q.get("citations")


class Judge:
    def __init__(self) -> None:
        from openai import AsyncOpenAI

        self.client = AsyncOpenAI(max_retries=4)
        self.model = get_settings().judge_model

    async def grade(self, q: dict, answer: str) -> tuple[float, str]:
        prompt = JUDGE_PROMPT.format(
            question=q["question"], as_of=q["as_of"], reference=q["answer"], answer=answer
        )
        resp = await self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            reasoning_effort="low",
        )
        try:
            data = json.loads(resp.choices[0].message.content or "{}")
            score = float(data.get("score", 0))
            return (score if score in (0, 0.5, 1) else 0.0), str(data.get("reason", ""))
        except (ValueError, TypeError):
            return 0.0, "judge output unparseable"


def score_citations(q: dict, pred: dict, pilot: PolicyPilot) -> dict:
    ref = q.get("citations") or []
    got = pred.get("citations") or []
    ref_docs = {c["doc_id"] for c in ref}
    ref_pairs = {(c["doc_id"], int(c["version"])) for c in ref}
    got_docs = {c["doc_id"] for c in got}
    got_pairs = {(c["doc_id"], int(c["version"])) for c in got}
    valid = 0
    for c in got:
        vs = [v for v in pilot.store.find(c["doc_id"], int(c["version"])) if not v.copy_of]
        if vs and normalize(c["quote"]) in normalize(pilot.store.get(vs[0].vid).text or ""):
            valid += 1
    reg_ref = {_reg_norm(r) for r in q.get("reg_refs") or []}
    reg_got = {_reg_norm(r) for r in pred.get("reg_refs") or []}
    reg_hit = sum(any(g.startswith(r) or r.startswith(g) for g in reg_got) for r in reg_ref)
    return {
        "cit_doc_recall": (len(ref_docs & got_docs) / len(ref_docs)) if ref_docs else None,
        "cit_docver_recall": (len(ref_pairs & got_pairs) / len(ref_pairs)) if ref_pairs else None,
        "cit_precision": (len(ref_pairs & got_pairs) / len(got_pairs))
        if (ref_pairs and got_pairs)
        else None,
        "quote_valid": (valid / len(got)) if got else None,
        "reg_recall": (reg_hit / len(reg_ref)) if reg_ref else None,
    }


async def run_eval(
    run_name: str,
    questions: list[dict] | None = None,
    concurrency: int = 6,
    pilot: PolicyPilot | None = None,
    ids: list[str] | None = None,
    subset: str | None = None,
) -> dict:
    questions = questions or load_questions()
    if ids:
        questions = [q for q in questions if q["id"] in set(ids)]
    if subset == "change":
        questions = [q for q in questions if change_sensitive(q)]
    own = pilot is None
    pilot = pilot or PolicyPilot()
    judge = Judge()
    sem = asyncio.Semaphore(concurrency)
    out_dir = get_settings().state_dir / "eval" / run_name
    out_dir.mkdir(parents=True, exist_ok=True)
    # resumable: rows already written (with an answer) are kept, the rest are (re)run
    partial = out_dir / "details.partial.jsonl"
    done: dict[str, dict] = {}
    if partial.exists():
        for line in partial.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if not str(row["prediction"].get("answer", "")).startswith("error:"):
                done[row["id"]] = row
    write_lock = asyncio.Lock()

    async def one(q: dict) -> dict:
        if q["id"] in done:
            row = done[q["id"]]
            if row.get("correct") is None and not row["prediction"].get("refused"):
                # answer kept from an earlier attempt; only the judge failed, so grade it now
                try:
                    row["correct"], row["judge_reason"] = await judge.grade(
                        q, row["prediction"]["answer"]
                    )
                except Exception as exc:
                    log.warning("judge failed again on %s: %s", q["id"], exc)
            return row
        async with sem:
            t0 = time.time()
            try:
                res = await pilot.ask(q["question"], date.fromisoformat(q["as_of"]))
                pred = res.prediction(q["id"])
                trace, usage, notes = res.trace, res.usage, res.citation_notes
            except Exception as exc:
                log.exception("question %s failed", q["id"])
                pred = {
                    "id": q["id"],
                    "answer": f"error: {exc}",
                    "as_of": q["as_of"],
                    "citations": [],
                    "reg_refs": [],
                    "refused": True,
                }
                trace, usage, notes = [], {}, [str(exc)]
            unanswerable = _is_unanswerable(q)
            if unanswerable:
                correct, reason = (1.0 if pred["refused"] else 0.0), "refusal expected"
            elif pred["refused"]:
                correct, reason = 0.0, "refused an answerable question"
            else:
                try:
                    correct, reason = await judge.grade(q, pred["answer"])
                except Exception as exc:  # keep the answer; grade later
                    log.warning("judge failed on %s: %s", q["id"], exc)
                    correct, reason = None, f"not judged: {type(exc).__name__}"
            row = {
                "id": q["id"],
                "qtype": q["qtype"],
                "as_of": q["as_of"],
                "question": q["question"],
                "reference": q["answer"],
                "prediction": pred,
                "correct": correct,
                "judge_reason": reason,
                "refusal_ok": pred["refused"] == unanswerable,
                **score_citations(q, pred, pilot),
                "tools": [t["tool"] for t in trace],
                "usage": usage,
                "citation_notes": notes,
                "seconds": round(time.time() - t0, 1),
            }
            log.info("%s %s correct=%s", q["id"], q["qtype"], correct)
            async with write_lock:
                with open(partial, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            return row

    rows = await asyncio.gather(*[one(q) for q in questions])
    rows.sort(key=lambda r: int(re.sub(r"\D", "", r["id"]) or 0))
    with open(out_dir / "predictions.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r["prediction"], ensure_ascii=False) + "\n")
    with open(out_dir / "details.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    summary = summarize(rows)
    summary["run"] = run_name
    summary["answer_model"] = get_settings().answer_model
    summary["releases_applied"] = json.loads(pilot.store.get_kv("releases_applied", "[]") or "[]")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    (out_dir / "summary.md").write_text(summary_markdown(summary))
    if own:
        await pilot.close()
    return summary


def _mean(values: list) -> float | None:
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 3) if vals else None


METRICS = [
    "correct",
    "refusal_ok",
    "cit_doc_recall",
    "cit_docver_recall",
    "cit_precision",
    "quote_valid",
    "reg_recall",
]


def summarize(rows: list[dict]) -> dict:
    by_type: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_type[r["qtype"]].append(r)
    table = {}
    for qtype, rs in sorted(by_type.items()):
        table[qtype] = {"n": len(rs), **{m: _mean([r[m] for r in rs]) for m in METRICS}}
    overall = {"n": len(rows), **{m: _mean([r[m] for r in rows]) for m in METRICS}}
    tokens_in = sum((r.get("usage") or {}).get("input_tokens", 0) for r in rows)
    tokens_out = sum((r.get("usage") or {}).get("output_tokens", 0) for r in rows)
    return {
        "overall": overall,
        "by_type": table,
        "tokens": {"input": tokens_in, "output": tokens_out},
        "mean_seconds": _mean([r["seconds"] for r in rows]),
        "failures": [
            {
                "id": r["id"],
                "qtype": r["qtype"],
                "correct": r["correct"],
                "reason": r["judge_reason"],
            }
            for r in rows
            if r["correct"] is None or r["correct"] < 1
        ],
        "not_judged": sum(1 for r in rows if r["correct"] is None),
    }


def _fmt(v) -> str:
    return "–" if v is None else (f"{v:.2f}" if isinstance(v, float) else str(v))


def summary_markdown(summary: dict) -> str:
    head = "| Type | n | Correct | Refusal OK | Cit. doc recall | Cit. doc+ver recall | Cit. precision | Quote valid | Reg-ref recall |"
    lines = [f"### Run `{summary.get('run')}`", "", head, "|" + "---|" * 9]
    for qtype, m in summary["by_type"].items():
        lines.append(f"| {qtype} | {m['n']} | " + " | ".join(_fmt(m[k]) for k in METRICS) + " |")
    m = summary["overall"]
    lines.append(
        f"| **overall** | **{m['n']}** | " + " | ".join(f"**{_fmt(m[k])}**" for k in METRICS) + " |"
    )
    lines += [
        "",
        f"Tokens: {summary['tokens']['input']:,} in / {summary['tokens']['output']:,} out; "
        f"mean {summary['mean_seconds']} s per question.",
    ]
    return "\n".join(lines) + "\n"


def runs_report(names: list[str] | None = None) -> str:
    """Markdown with the summary table of every run and a per-question diff across runs."""
    root = get_settings().state_dir / "eval"
    names = names or sorted(p.name for p in root.iterdir() if (p / "summary.json").exists())
    out = ["# Evaluation runs", "", "Generated by `uv run policy-pilot report`.", ""]
    details: dict[str, dict[str, dict]] = {}
    for name in names:
        summary = json.loads((root / name / "summary.json").read_text())
        out += [
            summary_markdown(summary),
            f"Releases applied: {summary.get('releases_applied')}",
            "",
        ]
        details[name] = {
            r["id"]: r
            for r in map(json.loads, (root / name / "details.jsonl").read_text().splitlines())
        }
    if len(details) > 1:
        ids = sorted({i for d in details.values() for i in d}, key=lambda i: int(i[1:]))
        changed = [i for i in ids if len({d[i]["correct"] for d in details.values() if i in d}) > 1]
        out += [
            "## Questions whose score changed between runs",
            "",
            "| Question | " + " | ".join(details) + " |",
            "|---|" + "---|" * len(details),
        ]
        for i in changed:
            out.append(
                f"| {i} | "
                + " | ".join(_fmt(d[i]["correct"]) if i in d else "–" for d in details.values())
                + " |"
            )
    return "\n".join(out) + "\n"
