# Plan 1: Fetch and parse the corpus

**Goal.** Turn 364 files from 5 systems (SharePoint .docx/.pdf, OpsWiki .html, mail .eml,
shared-drive copies, .xlsx/.pptx) into faithful plain text, so a quoted sentence can be
found verbatim later.

**Decisions**
- Data is not committed: `scripts/fetch_data.sh` sparse-clones `data/ changes/ eval/` from
  the challenge repo (idempotent).
- One parser per format, all emitting the same light markup: headings as lines, tables as
  `| a | b |` rows, list numbers kept (`1.`, `2.`), because reference quotes use them.
- .docx: walk the body in order (paragraphs + tables), resolve numbering (including
  style-level `numPr`).
- .pdf: PyMuPDF text, table cells via `get_textbox`; strip running headers/footers
  (lines repeated ≥3 times); re-join table rows split across pages.
- Scanned PDFs (7 files, no text layer): vision OCR with an OpenAI model, with tesseract
  as an offline fallback. Results are cached by sha256 in `cache/ocr/` and committed, so
  rebuilds are deterministic and free.
- .eml: headers + reflowed body (hard-wrapped lines joined).
- .xlsx/.pptx: `Sheet: name` / `Slide N` sections with tables and speaker notes.

**Risks.** Tesseract scrambled multi-column tables, so I moved to vision OCR. Ligatures
in PDF tables garbled the text, which `get_textbox` per cell fixed.

**Verification.** Coverage script: 191 of 196 reference quotes in the public questions are
found verbatim (normalised) in the parsed text of the cited version. The 5 misses are
3 quotes from documents that only exist after change releases, and 2 source formatting
quirks.
