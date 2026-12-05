"""Change-feed processor: applies ``changes/release-*/events.jsonl`` in order.

UPSERT  verify sha256 -> copy the file to its target path in the working
        corpus -> parse -> new version row (published = emitted_at, effective =
        effective_from, which may be in the future) -> recompute the lineage
        windows -> insert into LightRAG. The superseded version is kept.
RETIRE  keep the version for history, mark ``retired_on``; it drops out of
        search from that date (it stays readable via list_versions).
DELETE  records management removed the file: tombstone the version
        (``deleted_on``), drop its text, chunks and LightRAG entry, and delete
        the file from the working corpus.

Every event is recorded in ``change_events`` with what was done; re-running a
release is a no-op (events are idempotent by ``event_id``).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import shutil
from datetime import date, datetime
from pathlib import Path

from policy_pilot.config import get_settings
from policy_pilot.index import GraphIndex
from policy_pilot.ingest.corpus import compute_windows, describe_file, insert_row
from policy_pilot.store import Store

log = logging.getLogger(__name__)


def list_releases() -> list[Path]:
    root = get_settings().changes_dir
    return sorted(p for p in root.glob("release-*") if (p / "events.jsonl").exists())


def read_events(release: Path) -> list[dict]:
    with open(release / "events.jsonl", encoding="utf-8") as f:
        events = [json.loads(line) for line in f if line.strip()]
    # apply in emission order; the file order breaks ties
    return sorted(events, key=lambda e: e.get("emitted_at", ""))


def _emitted_date(event: dict) -> date:
    return datetime.fromisoformat(event["emitted_at"]).date()


async def apply_release(store: Store, release: Path, index: GraphIndex | None) -> list[dict]:
    applied = json.loads(store.get_kv("releases_applied", "[]") or "[]")
    results = []
    for ev in read_events(release):
        if store.event_applied(ev["event_id"]):
            results.append({"event_id": ev["event_id"], "outcome": "skipped (already applied)"})
            continue
        try:
            outcome, detail = await _apply_event(store, release, ev, index)
        except Exception as exc:  # recorded, never silently dropped
            log.exception("event %s failed", ev["event_id"])
            outcome, detail = "failed", f"{type(exc).__name__}: {exc}"
        row = {
            "event_id": ev["event_id"],
            "release": release.name,
            "emitted_at": ev.get("emitted_at"),
            "action": ev.get("action"),
            "doc_id": ev.get("doc_id"),
            "version": ev.get("version"),
            "effective_from": ev.get("effective_from"),
            "target_path": ev.get("target_path"),
            "applied_at": datetime.now().isoformat(timespec="seconds"),
            "outcome": outcome,
            "detail": detail,
            "raw_json": json.dumps(ev),
        }
        store.record_event(row)
        results.append(row)
        log.info("%s %s %s -> %s", release.name, ev["event_id"], ev.get("action"), outcome)
    if release.name not in applied:
        applied.append(release.name)
        store.set_kv("releases_applied", json.dumps(applied))
    return results


async def _apply_event(
    store: Store, release: Path, ev: dict, index: GraphIndex | None
) -> tuple[str, str]:
    action = (ev.get("action") or "").upper()
    s = get_settings()
    effective = ev.get("effective_from")
    pending_note = ""
    if effective and effective > _emitted_date(ev).isoformat():
        pending_note = f" Effective date {effective} is after the release date: pending until then."

    if action == "UPSERT":
        src = release / ev["file"]
        if not src.exists():
            return "failed", f"file missing: {ev['file']}"
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        if ev.get("sha256") and digest != ev["sha256"]:
            return "failed", f"sha256 mismatch (expected {ev['sha256'][:12]}…, got {digest[:12]}…)"
        target = s.files_dir / ev["target_path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        replaced_file = target.exists()
        shutil.copyfile(src, target)
        row, _ = describe_file(
            ev["target_path"],
            target,
            [],
            origin=release.name,
            published_on=_emitted_date(ev),
            event_meta={
                "doc_id": ev.get("doc_id"),
                "version": ev.get("version"),
                "effective_from": effective,
                "title": ev.get("title"),
                "source_system": ev.get("source_system"),
            },
        )
        existing = store.get(row["vid"])
        insert_row(store, row)
        sup = ev.get("supersedes") or {}
        sup_note = ""
        if sup.get("doc_id"):
            sup_vid = f"{sup['doc_id']}@{sup['version']}"
            store.add_edge(row["vid"], sup_vid, "supersedes", f"{ev['event_id']}")
            old = store.get(sup_vid)
            sup_note = f" Supersedes {sup['doc_id']} v{sup['version']}" + (
                f" (kept for history; in force until {effective})." if old else " (not found)."
            )
        compute_windows(store)
        indexed = "searchable via BM25; graph index: skipped (run `policy-pilot index`)."
        if index is not None:
            try:
                # replace any earlier copy (re-applied release, rebuilt store)
                with contextlib.suppress(Exception):
                    await index.delete(row["vid"])
                await index.insert_versions([store.get(row["vid"])])
                indexed = "indexed in BM25 and the LightRAG graph."
            except Exception as exc:  # store change stands; graph catches up later
                log.warning("graph insert failed for %s: %s", row["vid"], exc)
                indexed = (
                    f"searchable via BM25; graph insert failed ({type(exc).__name__}), "
                    "pending `policy-pilot index`."
                )
        return (
            "applied",
            f"{'Replaced' if existing else 'Added'} {row['doc_id']} v{row['version']} "
            f"(effective {effective}, published {row['published_on']}); file "
            f"{'overwritten' if replaced_file else 'created'} at {ev['target_path']}; {indexed}"
            + sup_note
            + pending_note,
        )

    if action == "RETIRE":
        targets = store.find(ev["doc_id"], ev.get("version")) if ev.get("doc_id") else []
        if not targets and ev.get("target_path"):
            targets = store.by_path(ev["target_path"])
        if not targets:
            return "failed", "no matching version to retire"
        for v in targets:
            store.update_version(v.vid, retired_on=effective)
            store.add_edge(ev["event_id"], v.vid, "retires", ev.get("comment"))
        return (
            "applied",
            f"Retired {', '.join(v.vid for v in targets)} from {effective}: excluded from search "
            f"for dates on/after {effective}, kept for history and earlier as-of dates."
            + pending_note,
        )

    if action == "DELETE":
        targets = store.by_path(ev["target_path"]) if ev.get("target_path") else []
        if not targets and ev.get("doc_id"):
            targets = store.find(ev["doc_id"], ev.get("version"))
        if not targets:
            return "failed", f"no version stored for {ev.get('target_path')}"
        graph_notes = []
        for v in targets:
            store.update_version(v.vid, deleted_on=effective, text=None)
            store.replace_chunks(v.vid, [])
            store.add_edge(ev["event_id"], v.vid, "deletes", ev.get("comment"))
            if v.copy_of:
                graph_notes.append(f"{v.vid} was never in the graph (unofficial copy)")
            elif index is not None:
                try:
                    await index.delete(v.vid)
                    graph_notes.append(f"{v.vid} removed from the graph")
                except Exception as exc:
                    graph_notes.append(f"graph delete for {v.vid} failed ({type(exc).__name__})")
            else:
                graph_notes.append(f"graph delete for {v.vid} pending")
        f = s.files_dir / ev["target_path"]
        removed = f.exists()
        if removed:
            f.unlink()
        return (
            "applied",
            f"Deleted {', '.join(v.vid for v in targets)} ({ev['target_path']}): text and search "
            f"chunks removed, tombstone kept for audit ({'; '.join(graph_notes)}); file "
            f"{'removed from' if removed else 'already absent in'} the working corpus. "
            "Official versions are unaffected.",
        )

    return "failed", f"unknown action {action!r}"


async def apply_all(store: Store, index: GraphIndex | None, upto: str | None = None) -> list[dict]:
    out = []
    for rel in list_releases():
        out.extend(await apply_release(store, rel, index))
        if upto and rel.name.startswith(upto):
            break
    return out


def changes_markdown(store: Store) -> str:
    lines = [
        "# Change feed log",
        "",
        "What PolicyPilot did for every event of every release, in the order applied. "
        "Generated from the `change_events` table (`uv run policy-pilot changes-log`).",
        "",
        "How the events are interpreted:",
        "",
        "- `published_on` = the event's `emitted_at` date; `effective_from` comes from the event. "
        "A version published before it takes effect is `pending`: shown as an upcoming change, "
        "never as the current rule (CPS-SOP-211 v3 between 11-25 and 12-01).",
        "- A bulletin's `effective_from` is the date the *bulletin* takes effect. The rule "
        "date inside it is read from its text. OB-2026-21 v1 says the $500 threshold starts "
        "12-01. v2 (a correction) narrows the scope to debit card and ATM claims and misstates "
        "the start as 11-25. v3 corrects that back to 12-01. Each correction supersedes the "
        "previous version from its own date. So the answer depends on the date: through "
        "11-26 the rule is $250 (CPS-SOP-211 v2) with $500 announced for 12-01. On 11-27 "
        "the bulletin in force (v2) claims $500 from 11-25, which conflicts with the "
        "procedure (v3 still pending), so an answer for that date must flag the conflict. "
        "From 11-28, v3 restores 12-01, and from 12-01 the threshold is $500.",
        "- RETIRE keeps the version for history and earlier as-of dates. DELETE removes text and "
        "search entries and keeps a tombstone. The official version a deleted copy pointed to "
        "is untouched.",
        "- Events are idempotent by `event_id`: re-running skips applied events and retries "
        "failed ones. A failed graph insert never blocks the store update; "
        "`policy-pilot index` adds missing versions to the graph later.",
        "",
    ]
    current = None
    for e in store.events():
        if e["release"] != current:
            current = e["release"]
            lines += [
                "",
                f"## {current}",
                "",
                "| Event | Action | Document | Effective | Outcome | What the system did |",
                "|---|---|---|---|---|---|",
            ]
        raw = json.loads(e["raw_json"] or "{}")
        doc = f"{e['doc_id']} v{e['version']}" if e["doc_id"] else raw.get("title", "")
        detail = (e["detail"] or "").replace("|", "/")
        comment = (raw.get("comment") or "").replace("|", "/")
        lines.append(
            f"| {e['event_id']} | {e['action']} | {doc} | {e['effective_from']} | "
            f"{e['outcome']} | {detail} Source note: {comment} |"
        )
    lines += _state_check(store)
    return "\n".join(lines) + "\n"


CHECK_DATES = ["2026-11-24", "2026-11-26", "2026-11-27", "2026-11-28", "2026-12-02"]


def _state_check(store: Store) -> list[str]:
    """Status of every version touched by the feed on the dates around the releases."""
    touched: set[str] = set()
    for e in store.events():
        if e["doc_id"]:
            touched.add(e["doc_id"])
        raw = json.loads(e["raw_json"] or "{}")
        if (raw.get("supersedes") or {}).get("doc_id"):
            touched.add(raw["supersedes"]["doc_id"])
        if e["target_path"]:
            touched.update(v.doc_id for v in store.by_path(e["target_path"]))
    lines = [
        "",
        "## Resulting state",
        "",
        "Status of every version the feed touched, as the retriever sees it on each date "
        "(`pending` = published, not yet effective; `unknown` = not yet published). "
        "Computed from the store, not written by hand.",
        "",
        "| Version | Effective | Published | " + " | ".join(CHECK_DATES) + " |",
        "|---|---|---|" + "---|" * len(CHECK_DATES),
    ]
    for doc in sorted(touched):
        for v in sorted(store.find(doc), key=lambda v: (v.version, v.vid)):
            states = [v.status_at(date.fromisoformat(d)) for d in CHECK_DATES]
            lines.append(
                f"| {v.vid} | {v.effective_from} | {v.published_on} | " + " | ".join(states) + " |"
            )
    return lines
