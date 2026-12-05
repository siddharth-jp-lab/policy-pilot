"""Text extraction for every corpus file type.

Every parser returns plain text in reading order. Tables are rendered as
pipe rows (``| a | b | c |``) because reference citations quote table rows in
that form. Text is kept as close to the source as possible so that quotes
can be verified word for word against it.
"""

from __future__ import annotations

import email
import email.policy
import re
from pathlib import Path

SUPPORTED_SUFFIXES = {".docx", ".pdf", ".html", ".htm", ".eml", ".xlsx", ".pptx", ".md", ".txt"}


def _clean_cell(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _pipe_row(cells: list[str]) -> str:
    return "| " + " | ".join(_clean_cell(c) for c in cells) + " |"


# --------------------------------------------------------------------------- docx
def parse_docx(path: Path) -> str:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(str(path))
    numbering = _DocxNumbering(doc)
    out: list[str] = []
    for block in doc.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = Paragraph(block, doc).text
            if text.strip():
                out.append(numbering.prefix(block) + text.strip())
        elif tag == "tbl":
            table = Table(block, doc)
            for row in table.rows:
                cells: list[str] = []
                prev = None
                for cell in row.cells:
                    # merged cells repeat the same object; keep one copy
                    if prev is not None and cell._tc is prev:
                        continue
                    prev = cell._tc
                    cells.append(cell.text)
                out.append(_pipe_row(cells))
    return "\n".join(out)


class _DocxNumbering:
    """Reconstruct Word auto-numbering ("1.", "2.") that python-docx drops."""

    def __init__(self, doc) -> None:
        from docx.oxml.ns import qn

        self._qn = qn
        self.fmt: dict[tuple[str, int], str] = {}
        self.counters: dict[str, list[int]] = {}
        self.style_numpr: dict = {}
        try:
            for st in doc.styles.element.findall(qn("w:style")):
                sppr = st.find(qn("w:pPr"))
                if sppr is not None and sppr.find(qn("w:numPr")) is not None:
                    self.style_numpr[st.get(qn("w:styleId"))] = sppr.find(qn("w:numPr"))
        except AttributeError:
            pass
        try:
            root = doc.part.numbering_part.element
        except (KeyError, NotImplementedError, AttributeError):
            return
        abstract: dict[str, dict[int, str]] = {}
        for an in root.findall(qn("w:abstractNum")):
            levels = {}
            for lvl in an.findall(qn("w:lvl")):
                fmt_el = lvl.find(qn("w:numFmt"))
                levels[int(lvl.get(qn("w:ilvl")))] = (
                    fmt_el.get(qn("w:val")) if fmt_el is not None else "decimal"
                )
            abstract[an.get(qn("w:abstractNumId"))] = levels
        for num in root.findall(qn("w:num")):
            aid = num.find(qn("w:abstractNumId")).get(qn("w:val"))
            for ilvl, fmt in abstract.get(aid, {}).items():
                self.fmt[(num.get(qn("w:numId")), ilvl)] = fmt

    def prefix(self, p) -> str:
        qn = self._qn
        ppr = p.find(qn("w:pPr"))
        numpr = ppr.find(qn("w:numPr")) if ppr is not None else None
        if numpr is None and ppr is not None and ppr.find(qn("w:pStyle")) is not None:
            numpr = self.style_numpr.get(ppr.find(qn("w:pStyle")).get(qn("w:val")))
        if numpr is None or numpr.find(qn("w:numId")) is None:
            return ""
        num_id = numpr.find(qn("w:numId")).get(qn("w:val"))
        ilvl_el = numpr.find(qn("w:ilvl"))
        ilvl = int(ilvl_el.get(qn("w:val"))) if ilvl_el is not None else 0
        fmt = self.fmt.get((num_id, ilvl), "bullet")
        counters = self.counters.setdefault(num_id, [0] * 9)
        counters[ilvl] += 1
        for deeper in range(ilvl + 1, 9):
            counters[deeper] = 0
        n = counters[ilvl]
        if fmt == "decimal":
            return f"{n}. "
        if fmt == "lowerLetter":
            return f"{chr(96 + n)}. " if n <= 26 else ""
        if fmt == "upperLetter":
            return f"{chr(64 + n)}. " if n <= 26 else ""
        return ""


# --------------------------------------------------------------------------- pdf
def parse_pdf(path: Path) -> str:
    import pymupdf as fitz

    from policy_pilot.ingest.ocr import ocr_pdf, pdf_needs_ocr

    if pdf_needs_ocr(path):
        return clean_paged_text(ocr_pdf(path))
    out: list[str] = []
    with fitz.open(str(path)) as pdf:
        for page in pdf:
            tables = []
            try:
                found = page.find_tables()
                tables = list(found.tables)
            except Exception:  # pragma: no cover - table detection is best effort
                tables = []
            table_rects = [fitz.Rect(t.bbox) for t in tables]
            items: list[tuple[float, str]] = []
            for t, rect in zip(tables, table_rects, strict=True):
                lines = []
                for row in t.rows:
                    # re-read each cell with get_textbox: find_tables' own text
                    # extraction scrambles ligatures ("atet station")
                    cells = [
                        _join_pdf_lines(page.get_textbox(fitz.Rect(c))) if c else ""
                        for c in row.cells
                    ]
                    if any(cells):
                        lines.append(_pipe_row(cells))
                items.append((rect.y0, "\n".join(lines)))
            for b in page.get_text("blocks"):
                x0, y0, x1, y1, text = b[0], b[1], b[2], b[3], b[4]
                brect = fitz.Rect(x0, y0, x1, y1)
                if any(brect.intersects(r) for r in table_rects):
                    continue
                text = _join_pdf_lines(text)
                if text:
                    items.append((y0, text))
            items.sort(key=lambda it: it[0])
            out.extend(t for _, t in items)
    return clean_paged_text("\n".join(out))


_SEP_ROW = re.compile(r"^\|(\s*:?-{3,}:?\s*\|)+\s*$")


def _cells(line: str) -> list[str] | None:
    line = line.strip()
    if not (line.startswith("|") and line.endswith("|")) or len(line) < 2:
        return None
    return [c.strip() for c in line[1:-1].split("|")]


def clean_paged_text(text: str) -> str:
    """Drop running headers/footers and re-join table rows split across pages.

    A table row whose first cell is empty, following a row with the same
    number of cells, is a continuation of that row (the row broke over a page).
    """
    lines = [ln.rstrip() for ln in text.splitlines()]
    counts: dict[str, int] = {}
    for ln in lines:
        if _cells(ln) is None and ln.strip():
            counts[ln.strip()] = counts.get(ln.strip(), 0) + 1
    boiler = {ln for ln, n in counts.items() if n >= 3 and len(ln) < 160}
    out: list[str] = []
    last_row_idx: int | None = None
    for ln in lines:
        s = ln.strip()
        if not s or s in boiler:
            continue
        cells = _cells(s)
        if cells is None:
            out.append(s)
            last_row_idx = None
            continue
        if _SEP_ROW.match(s) or not any(cells):
            continue  # markdown separator / empty row: keep the previous row open
        if last_row_idx is None and out:
            # a row may continue the table that ended just before a page footer
            prev_cells = _cells(out[-1])
            if prev_cells is not None:
                last_row_idx = len(out) - 1
        if last_row_idx is not None and cells and not cells[0]:
            prev = _cells(out[last_row_idx]) or []
            if len(prev) == len(cells):
                merged = [
                    (a + " " + b).strip() if b else a for a, b in zip(prev, cells, strict=True)
                ]
                out[last_row_idx] = _pipe_row(merged)
                continue
        out.append(_pipe_row(cells))
        last_row_idx = len(out) - 1
    return "\n".join(out)


def _join_pdf_lines(text: str) -> str:
    """Join soft-wrapped lines inside one PDF text block into a paragraph."""
    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    if not lines:
        return ""
    merged = lines[0]
    for ln in lines[1:]:
        if merged.endswith("-") and not merged.endswith(" -") and ln[:1].islower():
            merged = merged[:-1] + ln
        else:
            merged += " " + ln
    return merged


# --------------------------------------------------------------------------- html
def parse_html(path: Path) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return html_to_text(soup)


def html_to_text(soup) -> str:
    from bs4 import NavigableString, Tag

    out: list[str] = []
    block_tags = {
        "p",
        "div",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "pre",
        "blockquote",
        "title",
        "dt",
        "dd",
        "section",
        "article",
        "header",
        "footer",
        "nav",
        "td",
        "th",
    }

    def walk(node) -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                continue
            if not isinstance(child, Tag):
                continue
            if child.name == "ol":
                for i, li in enumerate(child.find_all("li", recursive=False), start=1):
                    text = _clean_cell(li.get_text(" ", strip=True))
                    if text:
                        out.append(f"{i}. {text}")
                continue
            if child.name == "table":
                for tr in child.find_all("tr"):
                    cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
                    if any(cells):
                        out.append(_pipe_row(cells))
                continue
            if child.name in block_tags:
                has_block_child = any(
                    isinstance(c, Tag) and (c.name in block_tags or c.name in ("table", "ul", "ol"))
                    for c in child.children
                )
                if has_block_child:
                    # emit direct text, then recurse
                    direct = "".join(
                        c if isinstance(c, NavigableString) else "" for c in child.children
                    ).strip()
                    if direct:
                        out.append(_clean_cell(direct))
                    walk(child)
                else:
                    text = _clean_cell(child.get_text(" ", strip=True))
                    if text:
                        out.append(text)
                continue
            walk(child)

    body = soup.body or soup
    if soup.title and soup.title.string:
        out.append(_clean_cell(soup.title.string))
    walk(body)
    return "\n".join(out)


# --------------------------------------------------------------------------- eml
def parse_eml(path: Path) -> str:
    msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    header = []
    for key in ("From", "To", "Cc", "Subject", "Date"):
        if msg.get(key):
            header.append(f"{key}: {_clean_cell(str(msg.get(key)))}")
    bodies: list[str] = []
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        ctype = part.get_content_type()
        if part.get_filename():
            continue
        if ctype == "text/plain":
            bodies.append(part.get_content())
        elif ctype == "text/html" and not bodies:
            from bs4 import BeautifulSoup

            bodies.append(html_to_text(BeautifulSoup(part.get_content(), "lxml")))
    body = "\n".join(bodies)
    body = _reflow_plain(body)
    return "\n".join(header) + "\n\n" + body


def _reflow_plain(text: str) -> str:
    """Join hard-wrapped lines of a plain-text email into paragraphs.

    Blank lines separate paragraphs; list items and header-ish lines keep their
    own line.
    """
    paras: list[str] = []
    cur: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            if cur:
                paras.append(" ".join(cur))
                cur = []
            continue
        stripped = line.strip()
        starts_item = bool(re.match(r"^(\d+[.)]|[-*•]|>|\|)\s", stripped)) or re.match(
            r"^[A-Z][A-Za-z-]+:\s", stripped
        )
        if starts_item and cur:
            paras.append(" ".join(cur))
            cur = []
        cur.append(stripped)
    if cur:
        paras.append(" ".join(cur))
    return "\n".join(paras)


# --------------------------------------------------------------------------- xlsx
def parse_xlsx(path: Path) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(str(path), data_only=True, read_only=True)
    out: list[str] = []
    for ws in wb.worksheets:
        out.append(f"Sheet: {ws.title}")
        for row in ws.iter_rows(values_only=True):
            cells = ["" if v is None else _fmt_cell(v) for v in row]
            while cells and not cells[-1]:
                cells.pop()
            if any(cells):
                out.append(_pipe_row(cells))
    wb.close()
    return "\n".join(out)


def _fmt_cell(v) -> str:
    import datetime as dt

    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time(0) else v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


# --------------------------------------------------------------------------- pptx
def parse_pptx(path: Path) -> str:
    from pptx import Presentation

    prs = Presentation(str(path))
    out: list[str] = []
    for i, slide in enumerate(prs.slides, start=1):
        out.append(f"Slide {i}")
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    t = "".join(r.text for r in para.runs).strip()
                    if t:
                        out.append(t)
            elif getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    out.append(_pipe_row([c.text for c in row.cells]))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                out.append(f"Notes: {notes}")
    return "\n".join(out)


def parse_file(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return parse_docx(path)
    if suffix == ".pdf":
        return parse_pdf(path)
    if suffix in (".html", ".htm"):
        return parse_html(path)
    if suffix == ".eml":
        return parse_eml(path)
    if suffix == ".xlsx":
        return parse_xlsx(path)
    if suffix == ".pptx":
        return parse_pptx(path)
    if suffix in (".md", ".txt"):
        return path.read_text(encoding="utf-8", errors="replace")
    raise ValueError(f"unsupported file type: {path}")
