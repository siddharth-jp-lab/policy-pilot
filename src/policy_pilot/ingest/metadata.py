"""Extract document metadata (ID, version, dates, status, lineage) from text.

The documents are the source of truth; the DMS registry export is a fallback
and a cross-check (see :mod:`policy_pilot.ingest.corpus`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from email.utils import parsedate_to_datetime

DOC_ID_RE = re.compile(
    r"\b(?:POL|CPS-SOP|DOP|JA|WI|FAQ-[A-Z]+|MEMO|OB|IA|CT|QA-RPT|RCSA|CCC-MIN|CCC-DECK|TRN|LTR|SCR|"
    r"TERMS|EML|XLS|PAGE|VDD)-[A-Z0-9]+(?:-[0-9]+)*\b"
)

MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
}


def parse_date(text: str | None) -> date | None:
    """Parse the date formats seen in the corpus (ISO, 'April 1, 2019', RFC 2822)."""
    if not text:
        return None
    s = text.strip()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.search(r"([A-Za-z]+)\.? (\d{1,2}),? (\d{4})", s)
    if m and m.group(1).lower() in MONTHS:
        return date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    try:
        return parsedate_to_datetime(s).date()
    except (TypeError, ValueError, IndexError):
        return None


def parse_version(text: str | None) -> int | None:
    if not text:
        return None
    m = re.search(r"v?\s*(\d+)(?:\.\d+)?", text.strip(), re.I)
    return int(m.group(1)) if m else None


# label aliases -> canonical field
LABELS: dict[str, str] = {
    "document id": "doc_id",
    "doc id": "doc_id",
    "memo id": "doc_id",
    "bulletin id": "doc_id",
    "report number": "doc_id",
    "report id": "doc_id",
    "title": "title",
    "subject": "title",
    "document type": "doc_type",
    "type": "doc_type",
    "report type": "doc_type",
    "version": "version",
    "status": "status",
    "status at issue": "status",
    "effective date": "effective",
    "effective": "effective",
    "effective / issued date": "effective",
    "effective/issued date": "effective",
    "effective/issued": "effective",
    "effective / issued": "effective",
    "edition / effective date": "effective",
    "issue date": "issued",
    "issued date": "issued",
    "issued": "issued",
    "date": "issued",
    "meeting date": "issued",
    "owner": "owner",
    "policy owner": "owner",
    "report owner": "owner",
    "review owner": "owner",
    "supersedes": "supersedes",
    "replaces": "replaces",
    "expires": "expires",
    "expiration date": "expires",
    "valid until": "expires",
    "sunset date": "expires",
}

_LABEL_ALT = "|".join(sorted((re.escape(k) for k in LABELS), key=len, reverse=True))
# "| Label | value |"
_TABLE_KV = re.compile(rf"^\|\s*\**({_LABEL_ALT})\**\s*\|\s*([^|]*?)\s*\|", re.I)
# "Label: value" (possibly several on one line, as in wiki meta lines)
_INLINE_KV = re.compile(rf"(?:^|\s)({_LABEL_ALT}):\s*(.+?)(?=\s+(?:{_LABEL_ALT}):\s|$)", re.I)


@dataclass
class DocMeta:
    doc_id: str | None = None
    version: int | None = None
    title: str | None = None
    doc_type: str | None = None
    status: str | None = None
    effective: date | None = None
    issued: date | None = None
    expires: date | None = None
    owner: str | None = None
    supersedes: str | None = None
    replaces: str | None = None
    raw: dict[str, str] = field(default_factory=dict)


def extract_meta(text: str, header_lines: int = 40, title_line_ids: bool = True) -> DocMeta:
    meta = DocMeta()
    seen: dict[str, str] = {}
    for line in text.splitlines()[:header_lines]:
        line = line.strip()
        pairs: list[tuple[str, str]] = []
        m = _TABLE_KV.match(line)
        if m:
            pairs.append((m.group(1), m.group(2)))
        elif not line.startswith("|"):
            pairs.extend((mm.group(1), mm.group(2)) for mm in _INLINE_KV.finditer(line))
        for label, value in pairs:
            key = LABELS[label.lower().strip()]
            value = value.strip().strip("*").strip()
            if value and key not in seen:
                seen[key] = value
    meta.raw = seen
    for line in text.splitlines()[:header_lines]:
        m = re.match(r"^\**Version\s+(\d+(?:\.\d+)?)\s*[—–-]\s*Effective\s+(.+?)\**$", line.strip())
        if m:
            seen.setdefault("version", m.group(1))
            seen.setdefault("effective", m.group(2))
            break
    if "doc_id" not in seen and title_line_ids:
        for line in text.splitlines()[:header_lines]:
            m = re.match(rf"^\**({DOC_ID_RE.pattern})\**\s+[—–-]\s+(.+)$", line.strip())
            if m:
                seen["doc_id"] = m.group(1)
                seen["_title_line"] = "1"
                seen.setdefault("title", m.group(2).strip())
                break
    if "doc_id" in seen:
        m = DOC_ID_RE.search(seen["doc_id"]) or re.match(r"[A-Z][A-Z0-9-]+", seen["doc_id"])
        meta.doc_id = m.group(0) if m else None
    meta.version = parse_version(seen.get("version"))
    meta.title = seen.get("title")
    meta.doc_type = seen.get("doc_type")
    meta.status = (seen.get("status") or "").lower() or None
    meta.effective = parse_date(seen.get("effective"))
    meta.issued = parse_date(seen.get("issued"))
    meta.expires = parse_date(seen.get("expires"))
    meta.owner = seen.get("owner")
    meta.supersedes = seen.get("supersedes")
    meta.replaces = seen.get("replaces")
    return meta


def doc_id_from_filename(name: str) -> str | None:
    m = DOC_ID_RE.match(name)
    return m.group(0) if m else None


def version_from_filename(name: str) -> int | None:
    m = re.search(r"[ _-]v(\d+)(?:\.\d+)?(?=[ ._)(-]|$)", name, re.I)
    return int(m.group(1)) if m else None


def date_from_filename(name: str) -> date | None:
    m = re.search(r"\((\d{4}-\d{2}-\d{2})\)", name)
    return parse_date(m.group(1)) if m else None


def email_date(text: str) -> date | None:
    m = re.search(r"^Date:\s*(.+)$", text, re.M)
    if not m:
        return None
    try:
        return parsedate_to_datetime(m.group(1).strip()).date()
    except (TypeError, ValueError):
        return parse_date(m.group(1))


DOC_TYPE_BY_PREFIX = [
    ("POL-", "policy"),
    ("CPS-SOP-", "procedure"),
    ("DOP-", "procedure"),
    ("JA-", "job_aid"),
    ("WI-", "work_instruction"),
    ("FAQ-", "faq"),
    ("MEMO-", "memo"),
    ("OB-", "ops_bulletin"),
    ("IA-", "audit_report"),
    ("CT-", "audit_report"),
    ("QA-RPT-", "audit_report"),
    ("RCSA-", "audit_report"),
    ("CCC-MIN-", "committee_minutes"),
    ("CCC-", "committee_deck"),
    ("TRN-", "training"),
    ("LTR-", "letter_template"),
    ("SCR-", "call_script"),
    ("TERMS-", "customer_agreement"),
    ("EML-", "email"),
    ("XLS-", "reference_table"),
    ("VDD-", "audit_report"),
    ("PAGE-", "wiki_page"),
]


def doc_type_for(doc_id: str | None) -> str:
    if not doc_id:
        return "other"
    for prefix, kind in DOC_TYPE_BY_PREFIX:
        if doc_id.startswith(prefix):
            return kind
    return "other"


# Record-type documents describe a point in time (decisions, findings, emails).
# They are never "superseded" by a later version; they are simply dated.
RECORD_TYPES = {
    "memo",
    "ops_bulletin",
    "audit_report",
    "committee_minutes",
    "committee_deck",
    "email",
    "training",
}

# Precedence used to resolve conflicts between in-force sources (higher wins),
# alongside recency: a later dated bulletin/memo can override an older SOP
# where it explicitly says so.
AUTHORITY_RANK = {
    "policy": 90,
    "customer_agreement": 80,
    "procedure": 70,
    "ops_bulletin": 65,
    "memo": 60,
    "reference_table": 55,
    "letter_template": 50,
    "call_script": 50,
    "job_aid": 45,
    "work_instruction": 45,
    "faq": 40,
    "committee_minutes": 35,
    "committee_deck": 35,
    "audit_report": 35,
    "training": 30,
    "email": 25,
    "unofficial_copy": 5,
    "other": 10,
}


def to_date(value: str | date | datetime | None) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return parse_date(value)
