"""Citation verification and expansion.

Every quote the model proposes is checked against the stored text of the
cited version:

1. exact match after light normalisation (case, whitespace, markdown marks,
   curly quotes, dashes) -> the quote is replaced by the *original* substring;
2. otherwise the best-matching line/sentence of that version is used if it is
   close enough (difflib ratio >= 0.8) -> "repaired";
3. otherwise the same quote is looked up in other versions of the same
   document that are in force on the as-of date -> version corrected;
4. otherwise the citation is dropped.

Verified quotes are then expanded: other in-force documents containing the
same sentence are added (procedures often repeat a policy sentence word for
word, and reviewers expect all of them).
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from datetime import date

from policy_pilot.ingest.metadata import AUTHORITY_RANK
from policy_pilot.store import Store, Version

_TRANS = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
        "–": "-",
        "—": "-",
        " ": " ",
        "|": " ",
        "#": " ",
        "_": " ",
    }
)
_DROP = {"*", "`"}  # emphasis/code marks: removed outright so "**X**." == "X."


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Lowercase + collapse whitespace/markup; map each output char to its source index."""
    out: list[str] = []
    idx: list[int] = []
    prev_space = True
    for i, raw in enumerate(text):
        if raw in _DROP:
            continue
        ch = raw.translate(_TRANS)
        if ch.isspace():
            if not prev_space:
                out.append(" ")
                idx.append(i)
            prev_space = True
            continue
        out.append(ch.lower())
        idx.append(i)
        prev_space = False
    while out and out[-1] == " ":
        out.pop()
        idx.pop()
    return "".join(out), idx


def normalize(text: str) -> str:
    return normalize_with_map(text)[0]


def _strip_list_marker(q: str) -> str:
    return re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", q.strip())


MAX_QUOTE = 400


def shorten_quote(quote: str, limit: int = MAX_QUOTE) -> str:
    """Trim an over-long verified quote to a prefix ending at a line or sentence boundary.

    A prefix of a verbatim substring is still verbatim, so the result stays verifiable.
    """
    if len(quote) <= limit:
        return quote
    head = quote[:limit]
    for sep in ("\n", ". ", "; "):
        cut = head.rfind(sep)
        if cut >= limit // 3:
            return head[: cut + (1 if sep != "\n" else 0)].rstrip()
    cut = head.rfind(" ")
    return head[: cut if cut > 0 else limit].rstrip()


@dataclass
class CheckedCitation:
    doc_id: str
    version: int
    quote: str
    status: str  # exact | repaired | version_corrected | expanded
    note: str = ""

    def to_dict(self) -> dict:
        return {"doc_id": self.doc_id, "version": self.version, "quote": self.quote}


class CitationChecker:
    def __init__(self, store: Store) -> None:
        self.store = store
        self._norm_cache: dict[str, tuple[str, list[int]]] = {}

    def _norm(self, v: Version) -> tuple[str, list[int]]:
        key = f"{v.vid}:{v.sha256}"
        if key not in self._norm_cache:
            text = v.text if v.text is not None else (self.store.get(v.vid).text or "")
            self._norm_cache[key] = normalize_with_map(text)
        return self._norm_cache[key]

    def _locate(self, v: Version, quote: str) -> str | None:
        """Return the original substring of v.text matching quote, or None."""
        text = v.text if v.text is not None else (self.store.get(v.vid).text or "")
        norm, idx = self._norm(v)
        q = normalize(_strip_list_marker(quote))
        if len(q) < 12:
            return None
        pos = norm.find(q)
        if pos < 0:
            return None
        start = idx[pos]
        end = idx[pos + len(q) - 1] + 1
        return text[start:end]

    def _best_line(self, v: Version, quote: str) -> tuple[str, float]:
        text = v.text if v.text is not None else (self.store.get(v.vid).text or "")
        q = normalize(quote)
        best, best_ratio = "", 0.0
        candidates: list[str] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            candidates.append(line)
            if len(line) > 220:
                candidates.extend(s.strip() for s in re.split(r"(?<=[.;:])\s+", line) if s.strip())
        for cand in candidates:
            ratio = difflib.SequenceMatcher(None, q, normalize(cand), autojunk=False).ratio()
            if ratio > best_ratio:
                best, best_ratio = cand, ratio
        return best, best_ratio

    def _resolve(self, doc_id: str, version: int | None) -> Version | None:
        if version is not None:
            for v in self.store.find(doc_id, int(version)):
                if not v.copy_of:
                    return v
        return None

    def verify(self, citations: list[dict], as_of: date) -> tuple[list[CheckedCitation], list[str]]:
        checked: list[CheckedCitation] = []
        problems: list[str] = []
        for c in citations:
            doc_id = str(c.get("doc_id", "")).strip()
            try:
                version = int(c.get("version")) if c.get("version") is not None else None
            except (TypeError, ValueError):
                version = None
            quote = str(c.get("quote", "")).strip()
            if not doc_id or not quote:
                problems.append(f"empty citation dropped: {c}")
                continue
            v = self._resolve(doc_id, version)
            if v is not None:
                exact = self._locate(v, quote)
                if exact:
                    checked.append(CheckedCitation(v.doc_id, v.version, exact, "exact"))
                    continue
            # try the other versions of this document, in-force first
            others = sorted(
                [o for o in self.store.find(doc_id) if not o.copy_of],
                key=lambda o: (o.status_at(as_of) != "in_force", -o.version),
            )
            found = None
            for o in others:
                exact = self._locate(o, quote)
                if exact:
                    found = CheckedCitation(
                        o.doc_id,
                        o.version,
                        exact,
                        "version_corrected",
                        f"quote is in v{o.version}, not v{version}",
                    )
                    break
            if found:
                checked.append(found)
                problems.append(f"{doc_id} v{version}: {found.note}")
                continue
            if v is not None:
                line, ratio = self._best_line(v, quote)
                if ratio >= 0.8:
                    checked.append(
                        CheckedCitation(
                            v.doc_id,
                            v.version,
                            line,
                            "repaired",
                            f"closest line (similarity {ratio:.2f})",
                        )
                    )
                    continue
            problems.append(f"{doc_id} v{version}: quote not found in the document; dropped")
        for cc in checked:
            if len(cc.quote) > MAX_QUOTE:
                problems.append(
                    f"{cc.doc_id} v{cc.version}: quote is {len(cc.quote)} characters; quote only the one "
                    "sentence or table row that states the fact"
                )
                cc.quote = shorten_quote(cc.quote)
        # one citation per document version (the first, which the model ranked highest)
        uniq: dict[tuple[str, int], CheckedCitation] = {}
        for cc in checked:
            uniq.setdefault((cc.doc_id, cc.version), cc)
        return list(uniq.values()), problems

    def expand(
        self, checked: list[CheckedCitation], as_of: date, max_extra: int = 3
    ) -> list[CheckedCitation]:
        """Add other in-force documents that contain a cited sentence verbatim."""
        have = {(c.doc_id, c.version) for c in checked}
        extra: list[tuple[int, CheckedCitation]] = []
        versions = [
            v
            for v in self.store.all_versions(include_text=True)
            if not v.copy_of
            and v.status_at(as_of) == "in_force"
            and v.doc_type != "unofficial_copy"
        ]
        for c in checked:
            q = normalize(c.quote)
            if len(q) < 40:
                continue
            for v in versions:
                if (v.doc_id, v.version) in have:
                    continue
                exact = self._locate(v, c.quote)
                if exact:
                    have.add((v.doc_id, v.version))
                    rank = AUTHORITY_RANK.get(v.doc_type, 10)
                    extra.append(
                        (
                            rank,
                            CheckedCitation(
                                v.doc_id,
                                v.version,
                                exact,
                                "expanded",
                                f"same sentence as {c.doc_id}",
                            ),
                        )
                    )
        extra.sort(key=lambda t: -t[0])
        return checked + [c for _, c in extra[:max_extra]]
