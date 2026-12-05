"""OCR for image-only PDFs.

Primary path: an OpenAI vision model transcribes each page to Markdown,
keeping tables as pipe rows (audit reports carry their findings in tables).
Results are cached by file sha256 under ``cache/ocr/`` and committed, so a
rebuild never repeats the vision calls. Fallback: local tesseract.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from policy_pilot.config import get_settings

log = logging.getLogger(__name__)

OCR_PROMPT = (
    "Transcribe this scanned page of a bank document exactly. Output Markdown. "
    "Copy every word verbatim (do not summarise, correct, or reword). "
    "Render tables as Markdown pipe tables with one table row per line; if a cell "
    "wraps over several lines, join it into one line. Skip page headers/footers "
    "that only repeat the document title, page number or 'Uncontrolled when printed'. "
    "Output only the transcription."
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _cache_path(digest: str) -> Path:
    return get_settings().cache_dir / "ocr" / f"{digest}.json"


def pdf_needs_ocr(path: Path) -> bool:
    import pymupdf

    with pymupdf.open(str(path)) as doc:
        return not any(page.get_text().strip() for page in doc)


def _render_pages(path: Path, dpi: int = 200) -> list[bytes]:
    import pymupdf

    with pymupdf.open(str(path)) as doc:
        return [page.get_pixmap(dpi=dpi).tobytes("png") for page in doc]


def _vision_page(png: bytes) -> str:
    from openai import OpenAI

    client = OpenAI()
    b64 = base64.b64encode(png).decode()
    resp = client.chat.completions.create(
        model=get_settings().ocr_model,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": OCR_PROMPT},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ],
            }
        ],
    )
    return (resp.choices[0].message.content or "").strip()


def _tesseract_page(png: bytes) -> str:
    out = subprocess.run(
        ["tesseract", "stdin", "stdout", "--psm", "6"], input=png, capture_output=True, check=False
    )
    return out.stdout.decode("utf-8", errors="replace")


def ocr_pdf(path: Path) -> str:
    digest = sha256_file(path)
    cache = _cache_path(digest)
    if cache.exists():
        return json.loads(cache.read_text())["text"]
    pages = _render_pages(path)
    engine = "vision"
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            texts = list(pool.map(_vision_page, pages))
    except Exception as exc:  # no key / network: fall back to tesseract
        if not shutil.which("tesseract"):
            raise
        log.warning("vision OCR failed for %s (%s); using tesseract", path.name, exc)
        engine = "tesseract"
        texts = [_tesseract_page(p) for p in pages]
    text = "\n".join(texts)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        json.dumps({"file": path.name, "engine": engine, "pages": len(pages), "text": text})
    )
    return text
