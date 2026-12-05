"""Build the version store from the corpus + registry.

Pipeline per file: parse text -> extract metadata from the document itself ->
fill gaps from the DMS registry -> record every disagreement -> assign lineage
(``family``) -> detect unofficial copies -> compute validity windows -> chunk.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import re
import shutil
from collections import defaultdict
from datetime import date
from pathlib import Path

from policy_pilot.config import get_settings
from policy_pilot.ingest.metadata import (
    DOC_ID_RE,
    RECORD_TYPES,
    date_from_filename,
    doc_id_from_filename,
    doc_type_for,
    email_date,
    extract_meta,
    parse_date,
    to_date,
    version_from_filename,
)
from policy_pilot.ingest.parsers import SUPPORTED_SUFFIXES, parse_file
from policy_pilot.store import Store

log = logging.getLogger(__name__)

SOURCE_BY_TOP = {
    "policy-portal": "PolicyHub",
    "sharepoint": "SharePoint",
    "wiki": "OpsWiki (Confluence)",
    "shared-drive": "Shared drive S:\\CPS\\Disputes",
    "email": "Email archive",
}


def family_of(doc_id: str) -> str:
    """Lineage key. DOP-2xx procedures were renumbered to CPS-SOP-2xx on 2023-06-05."""
    m = re.fullmatch(r"(?:DOP|CPS-SOP)-(\d+)", doc_id)
    if m:
        return f"SOP-{m.group(1)}"
    m = re.fullmatch(r"(XLS-[A-Z]+)(?:-V\d+)?", doc_id, re.I)
    if m:
        return m.group(1).upper()
    return doc_id


def location_flag(rel: str) -> str:
    if rel.startswith("shared-drive/"):
        return "shared-drive"
    if "/_page-history/" in rel:
        return "page-history"
    if "/_Versions/" in rel:
        return "versions"
    if "/_Archive/" in rel or "Archive (do not use)" in rel:
        return "archive"
    return ""


def sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_registry(path: Path) -> dict[str, list[dict]]:
    rows: dict[str, list[dict]] = defaultdict(list)
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows[r["path"]].append(r)
    return rows


# ---------------------------------------------------------------- text helpers
_HEADING = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+[A-Z][^|]{2,90}|Slide \d+|Sheet: .+|[A-Z][A-Za-z ,&/()'-]{2,60})$"
)


def chunk_text(text: str, target: int = 1400, hard: int = 2200) -> list[tuple[str, str]]:
    """Split into (heading, text) chunks along line boundaries."""
    chunks: list[tuple[str, str]] = []
    heading = ""
    cur: list[str] = []
    cur_heading = ""
    size = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        is_heading = bool(_HEADING.match(line.strip())) and len(line) < 100
        if cur and (
            size + len(line) > hard or (is_heading and size > target * 0.4) or size > target
        ):
            chunks.append((cur_heading, "\n".join(cur)))
            cur, size = [], 0
        if is_heading:
            heading = line.strip()
        if not cur:
            cur_heading = heading
        cur.append(line)
        size += len(line) + 1
    if cur:
        chunks.append((cur_heading, "\n".join(cur)))
    return chunks


_EXPIRY = re.compile(
    r"(?:until|through|thru|expires?(?: on)?|valid until|ends?(?: on)?|no later than)\s+"
    r"(?:end of day\s+|close of business\s+)?"
    r"(\d{4}-\d{2}-\d{2}|[A-Z][a-z]+ \d{1,2}, \d{4})",
)


def find_expiry(text: str) -> date | None:
    dates = [parse_date(m.group(1)) for m in _EXPIRY.finditer(text)]
    dates = [d for d in dates if d]
    return max(dates) if dates else None


# ---------------------------------------------------------------- build
def prepare_working_copy(force: bool = False) -> Path:
    """Copy the pristine corpus to the working copy that releases modify."""
    s = get_settings()
    dst = s.files_dir
    if dst.exists() and not force:
        return dst
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(s.corpus_dir, dst)
    return dst


def parse_cached(path: Path, digest: str) -> str:
    cache = get_settings().state_dir / "parse_cache" / f"{digest}.txt"
    if cache.exists():
        return cache.read_text(encoding="utf-8")
    text = parse_file(path)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(text, encoding="utf-8")
    return text


def describe_file(
    rel: str,
    path: Path,
    registry_rows: list[dict],
    *,
    origin: str = "corpus",
    published_on: date | None = None,
    event_meta: dict | None = None,
) -> tuple[dict, list[dict]]:
    """Return (version row, registry check rows) for one file."""
    digest = sha256_bytes(path)
    text = parse_cached(path, digest)
    name = path.name
    about = re.search(r"^Sheet: About$(.*?)(?=^Sheet: |\Z)", text, re.M | re.S)
    if path.suffix.lower() == ".xlsx" and about:
        meta = extract_meta(about.group(1), header_lines=60)
    else:
        # a filename that starts with a document ID is reliable; only fall back
        # to "ID — Title" lines when it does not (wiki pages)
        meta = extract_meta(text, title_line_ids=doc_id_from_filename(name) is None)
    reg = registry_rows[-1] if registry_rows else {}
    checks: list[dict] = []
    ev = event_meta or {}

    def check(field: str, reg_value, doc_value, resolution: str) -> None:
        checks.append(
            {
                "path": rel,
                "field": field,
                "registry_value": "" if reg_value is None else str(reg_value),
                "document_value": "" if doc_value is None else str(doc_value),
                "resolution": resolution,
            }
        )

    doc_id = (
        ev.get("doc_id")
        or (meta.doc_id if "doc_id" in meta.raw and not meta.raw.get("_title_line") else None)
        or doc_id_from_filename(name)
        or meta.doc_id
        or reg.get("doc_id")
        or None
    )
    if not doc_id:
        doc_id = "UNK-" + re.sub(r"[^A-Z0-9]+", "-", path.stem.upper()).strip("-")[:40]
    if reg.get("doc_id") and reg["doc_id"] != doc_id:
        check("doc_id", reg["doc_id"], doc_id, "document wins")
    elif not reg.get("doc_id") and registry_rows:
        check("doc_id", "", doc_id, "missing in registry; taken from document/filename")

    version = ev.get("version") or meta.version
    reg_version = int(reg["version"]) if reg.get("version", "").isdigit() else None
    if version is None:
        version = reg_version or version_from_filename(name) or 1
    elif reg_version is not None and reg_version != version:
        check("version", reg_version, version, "document wins")
    if len(registry_rows) > 1:
        check(
            "duplicate_rows",
            "; ".join(f"v{r['version']} {r['status']}" for r in registry_rows),
            f"v{version}",
            "one file, several registry rows; the file content decides the version",
        )

    is_email = path.suffix.lower() == ".eml"
    effective = (
        to_date(ev.get("effective_from"))
        or meta.effective
        or (email_date(text) if is_email else None)
        or date_from_filename(name)
    )
    reg_eff = parse_date(reg.get("effective_date"))
    if effective and reg_eff and effective != reg_eff and not ev:
        check("effective_date", reg_eff, effective, "document wins")
    if not effective:
        effective = reg_eff or meta.issued or parse_date(reg.get("last_modified"))
        if registry_rows and not reg_eff:
            check("effective_date", "", effective, "missing in both; used issue/last-modified date")
    issued = meta.issued or (email_date(text) if is_email else None)
    known = [d for d in (issued, effective) if d]
    published = published_on or (min(known) if known else None)

    reg_status = (reg.get("status") or "").lower() or None
    if registry_rows and not reg_status:
        check("status", "", meta.status, "missing in registry; lifecycle derived from dates")

    doc_type = doc_type_for(doc_id)
    loc = location_flag(rel)
    expires = meta.expires
    if reg_status == "expired" and not expires:
        expires = find_expiry(text)

    row = {
        "vid": f"{doc_id}@{version}",
        "doc_id": doc_id,
        "version": int(version),
        "family": family_of(doc_id),
        "title": ev.get("title") or meta.title or reg.get("title") or path.stem,
        "doc_type": doc_type,
        "source_system": reg.get("source_system")
        or ev.get("source_system")
        or SOURCE_BY_TOP.get(rel.split("/", 1)[0], ""),
        "path": rel,
        "sha256": digest,
        "effective_from": effective.isoformat() if effective else None,
        "effective_to": None,
        "published_on": published.isoformat() if published else None,
        "expires_on": expires.isoformat() if expires else None,
        "retired_on": None,
        "deleted_on": None,
        "registry_status": reg_status,
        "text_status": meta.status,
        "location_flag": loc,
        "copy_of": None,
        "is_record": int(doc_type in RECORD_TYPES),
        "owner": meta.owner or reg.get("owner"),
        "supersedes": meta.supersedes,
        "replaces": meta.replaces,
        "origin": origin,
        "meta_json": json.dumps(meta.raw),
        "text": text,
    }
    return row, checks


def _copy_rank(row: dict) -> int:
    """Higher = more likely the official copy."""
    rank = 3
    if row["location_flag"] == "shared-drive":
        rank = 0
    elif "(from wiki)" in row["path"] or "(copy)" in row["path"].lower():
        rank = 1
    return rank


def assign_copies(rows: list[dict]) -> None:
    by_key: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for r in rows:
        by_key[(r["doc_id"], r["version"])].append(r)
    for (doc_id, version), group in by_key.items():
        if len(group) == 1:
            if group[0]["location_flag"] == "shared-drive":
                group[0]["doc_type"] = "unofficial_copy"
            continue
        group.sort(key=_copy_rank, reverse=True)
        official = group[0]
        for i, r in enumerate(group[1:], start=1):
            r["vid"] = f"{doc_id}@{version}#copy{i}"
            r["copy_of"] = official["vid"]
            if r["location_flag"] == "shared-drive":
                r["doc_type"] = "unofficial_copy"


def compute_windows(store: Store) -> None:
    """Set effective_to for every version from its successor in the lineage."""
    families = [
        r["family"] for r in store.conn.execute("SELECT DISTINCT family FROM versions").fetchall()
    ]
    for fam in families:
        versions = [v for v in store.family(fam) if v.copy_of is None and v.deleted_on is None]
        if not versions:
            continue
        # shared-drive stragglers never end an official version's window
        official = [v for v in versions if v.location_flag != "shared-drive"]
        stray = [v for v in versions if v.location_flag == "shared-drive"]
        official.sort(key=lambda v: (v.effective_from or "", v.doc_id.startswith("CPS"), v.version))
        for cur, nxt in zip(official, official[1:], strict=False):
            if nxt.effective_from and (
                cur.effective_to is None or cur.effective_to != nxt.effective_from
            ):
                store.update_version(cur.vid, effective_to=nxt.effective_from)
                store.add_edge(nxt.vid, cur.vid, "supersedes", "lineage order")
        if official:
            store.update_version(official[-1].vid, effective_to=None)
        for v in stray:
            later = [o for o in official if (o.effective_from or "") > (v.effective_from or "")]
            if later:
                store.update_version(v.vid, effective_to=later[0].effective_from)
                store.add_edge(later[0].vid, v.vid, "supersedes", "official successor")
    # copies share the window of their official version
    for v in store.all_versions():
        if v.copy_of:
            off = store.get(v.copy_of)
            if off:
                store.update_version(v.vid, effective_to=off.effective_to)


def add_reference_edges(store: Store, row: dict) -> None:
    mentioned = sorted(set(DOC_ID_RE.findall(row["text"] or "")) - {row["doc_id"]})
    for doc_id in mentioned:
        store.add_edge(row["vid"], doc_id, "references")
    if row.get("copy_of"):
        store.add_edge(row["vid"], row["copy_of"], "copy_of")
    for field_name in ("replaces",):
        val = row.get(field_name)
        if val:
            for doc_id in DOC_ID_RE.findall(val):
                store.add_edge(row["vid"], doc_id, field_name)


def insert_row(store: Store, row: dict) -> None:
    store.upsert_version(row)
    store.replace_chunks(row["vid"], chunk_text(row["text"] or ""))
    add_reference_edges(store, row)


def build_store(store: Store | None = None, *, fresh: bool = True) -> Store:
    s = get_settings()
    if fresh and s.store_path.exists():
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(s.store_path) + suffix)
            if p.exists():
                p.unlink()
    store = store or Store()
    root = prepare_working_copy(force=fresh)
    registry = load_registry(s.registry_csv)
    rows: list[dict] = []
    checks: list[dict] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        rel = path.relative_to(root).as_posix()
        row, chk = describe_file(rel, path, registry.get(rel, []))
        rows.append(row)
        checks.extend(chk)
    for rel in registry:
        if not (root / rel).exists():
            checks.append(
                {
                    "path": rel,
                    "field": "file",
                    "registry_value": "listed",
                    "document_value": "missing",
                    "resolution": "ignored",
                }
            )
    assign_copies(rows)
    for row in rows:
        insert_row(store, row)
    with store.tx() as c:
        c.execute("DELETE FROM registry_checks")
        c.executemany(
            "INSERT INTO registry_checks(path, field, registry_value, document_value, resolution)"
            " VALUES (:path, :field, :registry_value, :document_value, :resolution)",
            checks,
        )
    compute_windows(store)
    store.set_kv("built_at", date.today().isoformat())
    store.set_kv("releases_applied", "[]")
    log.info("store built: %d versions, %d registry checks", len(rows), len(checks))
    return store
