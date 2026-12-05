"""Regulation E / Z / CC text for any date.

Local versioned copies (``data/real/regulations``, eCFR point-in-time since
2017-01-01) are used first; the live eCFR versioner API is the fallback.
"""

from __future__ import annotations

import csv
import hashlib
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

from policy_pilot.config import get_settings

ECFR = "https://www.ecfr.gov/api/versioner/v1"
USER_AGENT = "PolicyPilot/0.1 (regulation lookup; educational project)"


@lru_cache(maxsize=1)
def _index() -> list[dict]:
    path = get_settings().real_dir / "regulations/versions_index.csv"
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def parse_citation(ref: str) -> tuple[str, str | None]:
    """'12 CFR 1005.11(c)(2)(i)' -> ('1005.11', '(c)(2)(i)')."""
    ref = ref.replace("§", "").replace("12 CFR", "").strip()
    m = re.search(r"(10\d\d|229)\.(\d+)((?:\([a-z0-9]+\))*)", ref, re.I)
    if not m:
        raise ValueError(f"cannot parse regulation citation: {ref!r}")
    return f"{m.group(1)}.{m.group(2)}", (m.group(3) or None)


def _pick(section_id: str, as_of: date) -> dict | None:
    rows = [r for r in _index() if r["section_id"] == section_id]
    d = as_of.isoformat()
    best = None
    for r in rows:
        if r["version_effective_date"] <= d and (
            not r["next_version_date"] or d < r["next_version_date"]
        ):
            best = r
    if best is None and rows:
        # before 2017: eCFR history starts 2017-01-01; use the earliest version
        best = min(rows, key=lambda r: r["version_effective_date"])
        best = dict(best, note="eCFR history starts 2017-01-01; earliest available version shown")
    return best


def _strip_front_matter(text: str) -> str:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            return text[end + 4 :].lstrip()
    return text


def _paragraph(text: str, para: str) -> str:
    """Return the block for paragraph like '(c)(2)': from its marker to the next sibling."""
    labels = re.findall(r"\(([a-z0-9]+)\)", para, re.I)
    if not labels:
        return text
    lines = text.splitlines()
    top = labels[0]
    start = None
    for i, ln in enumerate(lines):
        if re.match(rf"^\({re.escape(top)}\)", ln.strip()):
            start = i
            break
    if start is None:
        return text
    end = len(lines)
    nxt = chr(ord(top) + 1) if len(top) == 1 and top.isalpha() else None
    if nxt:
        for j in range(start + 1, len(lines)):
            if re.match(rf"^\({nxt}\)", lines[j].strip()):
                end = j
                break
    return "\n".join(lines[start:end])


def regulation_text(ref: str, as_of: date, max_chars: int = 9000) -> dict:
    section_id, para = parse_citation(ref)
    row = _pick(section_id, as_of)
    if row is None:
        return live_ecfr(section_id, as_of, para, max_chars)
    path = get_settings().real_dir / row["file"]
    body = _strip_front_matter(path.read_text(encoding="utf-8"))
    excerpt = _paragraph(body, para) if para else body
    return {
        "citation": f"12 CFR {section_id}{para or ''}",
        "title": row["title"],
        "version_effective_date": row["version_effective_date"],
        "next_version_date": row["next_version_date"] or None,
        "source": row["source_url"],
        "note": row.get("note"),
        "text": excerpt[:max_chars],
        "truncated": len(excerpt) > max_chars,
    }


def official_interpretation(section_id: str, as_of: date, max_chars: int = 9000) -> dict:
    """Supplement I commentary for a Reg E or Reg Z section on a date."""
    section_id, _ = parse_citation(section_id)
    part, sec = section_id.split(".")
    if part == "1005":
        key = "supplement-i"
        rows = [r for r in _index() if r["section_id"].lower() in (key, "supplement i")]
        if not rows:
            rows = [
                r
                for r in _index()
                if "supplement" in r["section_id"].lower() and r["regulation"] == "reg-e"
            ]
    else:
        rows = [r for r in _index() if r["section_id"].lower() == f"supplement-i-{section_id}"]
    d = as_of.isoformat()
    rows = sorted(rows, key=lambda r: r["version_effective_date"])
    pick = None
    for r in rows:
        if r["version_effective_date"] <= d:
            pick = r
    pick = pick or (rows[0] if rows else None)
    if not pick:
        return {"error": f"no official interpretation found for {section_id}"}
    body = _strip_front_matter((get_settings().real_dir / pick["file"]).read_text(encoding="utf-8"))
    if part == "1005":
        m = re.search(
            rf"^#+\s*Section 1005\.{sec}\b.*?(?=^#+\s*Section 1005\.\d+\b|\Z)", body, re.M | re.S
        )
        body = m.group(0) if m else body
    return {
        "citation": f"Supplement I to Part {part}, comment {sec}",
        "version_effective_date": pick["version_effective_date"],
        "source": pick["source_url"],
        "text": body[:max_chars],
        "truncated": len(body) > max_chars,
    }


def live_ecfr(section_id: str, as_of: date, para: str | None, max_chars: int) -> dict:
    """Fetch a section from the eCFR versioner API (cached on disk)."""
    import httpx
    from bs4 import BeautifulSoup

    part = section_id.split(".")[0]
    url = f"{ECFR}/full/{as_of.isoformat()}/title-12.xml?part={part}&section={section_id}"
    cache = (
        get_settings().state_dir / "ecfr_cache" / (hashlib.sha1(url.encode()).hexdigest() + ".xml")
    )
    if cache.exists():
        xml = cache.read_text(encoding="utf-8")
    else:
        try:
            resp = httpx.get(
                url,
                headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"},
                timeout=30,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            return {"error": f"eCFR request failed: {exc}", "source": url}
        xml = resp.text
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(xml, encoding="utf-8")
    text = BeautifulSoup(xml, "xml").get_text("\n", strip=True)
    excerpt = _paragraph(text, para) if para else text
    return {
        "citation": f"12 CFR {section_id}{para or ''}",
        "version_effective_date": as_of.isoformat(),
        "source": url,
        "text": excerpt[:max_chars],
        "truncated": len(excerpt) > max_chars,
    }


def list_sections() -> list[str]:
    return sorted({r["section_id"] for r in _index()})


def regulation_files() -> list[Path]:
    root = get_settings().real_dir / "regulations"
    return sorted(root.rglob("*.md"))
