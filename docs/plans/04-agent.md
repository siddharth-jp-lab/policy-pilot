# Plan 4: Agent and citation verification

**Goal.** Answer like a careful compliance analyst: a direct answer for the as-of date, the
governing source, and exact quotes.

**Decisions**
- OpenAI Responses API tool loop (gpt-5.5, reasoning effort medium). Tools: search_documents,
  read_document, list_versions, related_documents, compute_deadline, elapsed_days,
  lookup_case, query_case_database (read-only SQL), regulation_text,
  official_interpretation, submit_answer.
- Dates and arithmetic are never left to the model: business days come from the Federal
  Reserve holiday calendar, and case facts come from SQL.
- The system prompt encodes the authority order (regulation floor > policy > procedure >
  dated bulletin/memo > job aids/wiki/FAQ > email; unofficial copies are never authoritative)
  and the refusal rule.
- `submit_answer` is checked in code. Every quote must occur in the cited version
  (normalised for case, whitespace, curly quotes and markdown marks). The fallbacks are: a
  wrong version is corrected to the version that contains the quote; a near-miss is
  repaired to the closest line (similarity ≥ 0.8); anything else is dropped and the model is
  asked to resubmit (up to 3 attempts).
- Accepted citations are then expanded with other in-force documents containing the same
  sentence (procedures repeat policy sentences), ranked by authority.
- Budget: at most 7 searches and 18 tool calls per question, enforced in code.

**Deviation.** gpt-5.5 rejects function tools with reasoning on Chat Completions, so the
loop uses the Responses API with `previous_response_id`.
