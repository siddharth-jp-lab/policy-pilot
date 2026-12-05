"""Hybrid retrieval with date and lifecycle filtering.

Candidates come from two retrievers:

* LightRAG (``mix`` mode): vector chunks + knowledge-graph entities/relations;
* SQLite FTS5 (BM25) over our own section chunks — exact terms, IDs, queue names.

Both are fused with reciprocal-rank fusion at the *version* level, then every
version is labelled with its lifecycle state on the requested ``as_of`` date.
By default only versions in force on that date are returned (plus dated
records), and the caller is told which out-of-force versions also matched.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from policy_pilot.index import GraphIndex, split_vids
from policy_pilot.store import Store, Version

log = logging.getLogger(__name__)

STOP = set(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "must",
        "my",
        "of",
        "on",
        "or",
        "our",
        "should",
        "so",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "under",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "harborline",
        "bank",
        "s",
    ]
)

VISIBLE_DEFAULT = {"in_force", "expired", "pending"}


def fts_query(text: str) -> str:
    terms = []
    for tok in re.findall(r"[A-Za-z0-9$][A-Za-z0-9$.\-]*", text):
        t = tok.strip(".-").lower()
        if not t or t in STOP or len(t) < 2:
            continue
        terms.append(t)
    # document IDs and multi-part tokens are quoted as phrases
    quoted = ['"' + t.replace('"', "") + '"' for t in dict.fromkeys(terms)]
    return " OR ".join(quoted[:24]) or '""'


def query_terms(text: str) -> list[str]:
    return [
        t
        for t in (
            tok.strip(".-").lower() for tok in re.findall(r"[A-Za-z0-9$][A-Za-z0-9$.\-]*", text)
        )
        if t and t not in STOP and len(t) > 1
    ]


def best_window(text: str, terms: list[str], max_chars: int = 900) -> str:
    """The lines of ``text`` that best match ``terms``, kept in document order."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    if len(text) <= max_chars:
        return text
    tset = set(terms)

    def score(line: str) -> float:
        words = set(query_terms(line))
        return len(words & tset) + 0.001 * min(len(line), 300)

    order = sorted(range(len(lines)), key=lambda i: -score(lines[i]))
    keep: set[int] = set()
    size = 0
    for i in order:
        if size + len(lines[i]) > max_chars and keep:
            break
        keep.add(i)
        size += len(lines[i]) + 1
    out, prev = [], None
    for i in sorted(keep):
        if prev is not None and i != prev + 1:
            out.append("...")
        out.append(lines[i] if len(lines[i]) <= max_chars else lines[i][:max_chars])
        prev = i
    return "\n".join(out)


@dataclass
class Hit:
    version: Version
    status: str
    score: float = 0.0
    passages: list[str] = field(default_factory=list)
    graph_facts: list[str] = field(default_factory=list)

    def to_dict(self, max_passage_chars: int = 900) -> dict:
        v = self.version
        return {
            "doc_id": v.doc_id,
            "version": v.version,
            "title": v.title,
            "doc_type": v.doc_type,
            "source": v.source_system,
            "path": v.path,
            "status_on_as_of": self.status,
            "effective_from": v.effective_from,
            "effective_to": v.effective_to,
            "unofficial_copy_of": v.copy_of,
            "passages": [p[:max_passage_chars] for p in self.passages[:2]],
            "graph_facts": self.graph_facts[:2],
        }


class Retriever:
    def __init__(self, store: Store, index: GraphIndex | None) -> None:
        self.store = store
        self.index = index

    async def search(
        self,
        query: str,
        as_of: date,
        *,
        include_history: bool = False,
        doc_types: list[str] | None = None,
        limit: int = 8,
    ) -> dict:
        terms = query_terms(query)
        ranked: dict[str, float] = defaultdict(float)
        passages: dict[str, list[str]] = defaultdict(list)
        facts: dict[str, list[str]] = defaultdict(list)

        # ---- BM25 over our chunks
        try:
            rows = self.store.fts(fts_query(query), limit=80)
        except Exception as exc:  # malformed FTS query
            log.warning("fts failed: %s", exc)
            rows = []
        seen_rank: dict[str, int] = {}
        for r in rows:
            vid = r["vid"]
            if vid not in seen_rank:
                seen_rank[vid] = len(seen_rank)
                ranked[vid] += 1.0 / (60 + seen_rank[vid])
            if len(passages[vid]) < 3:
                passages[vid].append(r["text"])

        # ---- LightRAG (vector + graph)
        if self.index is not None:
            try:
                data = await self.index.retrieve(query)
            except Exception as exc:  # index unavailable: degrade to BM25 only
                log.warning("lightrag retrieval failed: %s", exc)
                data = {}
            for rank, ch in enumerate(data.get("chunks", [])):
                for vid in split_vids(ch.get("file_path")):
                    ranked[vid] += 1.2 / (60 + rank)
                    text = re.sub(r"^\[Document [^\]]*\]\s*", "", ch.get("content", ""))
                    if len(passages[vid]) < 3 and text not in passages[vid]:
                        passages[vid].insert(0, text)
            for rank, e in enumerate(data.get("entities", [])[:30]):
                for vid in split_vids(e.get("file_path")):
                    ranked[vid] += 0.4 / (60 + rank)
                    if len(facts[vid]) < 4:
                        facts[vid].append(
                            f"{e.get('entity_name')}: {e.get('description', '')[:240]}"
                        )
            for rank, rel in enumerate(data.get("relationships", [])[:30]):
                for vid in split_vids(rel.get("file_path")):
                    ranked[vid] += 0.4 / (60 + rank)
                    if len(facts[vid]) < 4:
                        facts[vid].append(
                            f"{rel.get('src_id')} -> {rel.get('tgt_id')}: "
                            f"{rel.get('description', '')[:240]}"
                        )

        # ---- lifecycle labelling + filtering
        visible: list[Hit] = []
        hidden: list[dict] = []
        for vid, score in sorted(ranked.items(), key=lambda kv: -kv[1]):
            v = self.store.get(vid)
            if v is None:
                continue
            if doc_types and v.doc_type not in doc_types:
                continue
            status = v.status_at(as_of)
            hit = Hit(v, status, score, passages.get(vid, []), facts.get(vid, []))
            if status in VISIBLE_DEFAULT or (include_history and status != "unknown"):
                visible.append(hit)
            else:
                hidden.append(
                    {
                        "doc_id": v.doc_id,
                        "version": v.version,
                        "title": v.title,
                        "status_on_as_of": "published_after_as_of"
                        if status == "unknown"
                        else status,
                    }
                )
        # collapse copies onto their official version when both match
        out: list[Hit] = []
        seen_keys: set[tuple[str, int]] = set()
        for h in visible:
            key = (h.version.doc_id, h.version.version)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            if not h.passages:
                h.passages = [c["text"] for c in self.store.chunks_for(h.version.vid)[:1]]
            h.passages = [best_window(p, terms) for p in h.passages]
            out.append(h)
            if len(out) >= limit:
                break
        return {
            "as_of": as_of.isoformat(),
            "results": [h.to_dict() for h in out],
            "also_matched_not_in_force": hidden[:12],
        }

    # ------------------------------------------------------------------
    def passages_in(self, vid: str, focus: str | None, k: int = 4) -> list[str]:
        chunks = self.store.chunks_for(vid)
        if not focus:
            return [c["text"] for c in chunks[:k]]
        try:
            rows = self.store.conn.execute(
                """SELECT c.text FROM chunks_fts JOIN chunks c ON c.chunk_id = chunks_fts.rowid
                   WHERE chunks_fts MATCH ? AND c.vid = ? ORDER BY bm25(chunks_fts) LIMIT ?""",
                (fts_query(focus), vid, k),
            ).fetchall()
        except Exception:
            rows = []
        return [r["text"] for r in rows] or [c["text"] for c in chunks[:k]]
