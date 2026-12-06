"""LightRAG knowledge graph + vector index over every document version.

Each version is inserted as its own LightRAG document with ``id == file_path
== vid`` (e.g. ``CPS-SOP-211@2``), so every chunk, entity and relation that
LightRAG returns can be mapped back to an exact version in the store, where
the as-of filter and quote verification happen.
"""

from __future__ import annotations

import asyncio
import logging
import os
from functools import partial
from typing import Any

from policy_pilot.config import get_settings
from policy_pilot.store import Store, Version

log = logging.getLogger(__name__)

ENTITY_GUIDANCE = """\
- Document: a bank policy, procedure (SOP/DOP), job aid, work instruction, memo, ops bulletin,
  audit or testing report, committee minutes, letter template, customer agreement or email.
  Use the document ID as the name (e.g. CPS-SOP-211, POL-001, MEMO-2021-08).
- Regulation: a Regulation E / Z provision (e.g. 12 CFR 1005.11(c)(2)).
- Requirement: a rule, time limit, threshold or obligation (e.g. "provisional credit within
  10 business days", "auto-credit threshold $250").
- Role: a person or job title (owner, approver, action owner).
- Team: an organisational unit (Claims Intake, Fraud Operations, Disputes QA...).
- System: an application or queue (ClaimTrack 2.0, CardView, Corvane Card Services, FRAUD-ELDER-INTAKE).
- Product: an account or payment product (debit card, FlexCard prepaid, QuickSend, credit card).
- Finding: an audit or testing finding, action item or committee decision.
- Event: a dated change (renumbering, system go-live, temporary exception, effective date).
"""


def _header(v: Version) -> str:
    window = f"effective {v.effective_from or 'unknown'}"
    window += f" until {v.effective_to}" if v.effective_to else " (no successor)"
    copy = f" Unofficial copy of {v.copy_of}." if v.copy_of else ""
    return (
        f"[Document {v.doc_id} version {v.version} — {v.title}. Type: {v.doc_type}. "
        f"Source: {v.source_system}. {window}.{copy}]\n\n"
    )


class GraphIndex:
    """Thin async wrapper around one LightRAG instance."""

    def __init__(self) -> None:
        self._rag = None
        self._lock = asyncio.Lock()

    async def rag(self):
        if self._rag is not None:
            return self._rag
        async with self._lock:
            if self._rag is not None:
                return self._rag
            from lightrag import LightRAG
            from lightrag.llm.openai import openai_complete_if_cache, openai_embed
            from lightrag.utils import EmbeddingFunc

            s = get_settings()
            s.lightrag_dir.mkdir(parents=True, exist_ok=True)

            async def llm(prompt, system_prompt=None, history_messages=None, **kwargs) -> str:
                kwargs.pop("hashing_kv", None)
                kwargs.setdefault("reasoning_effort", os.getenv("INGEST_REASONING", "low"))
                return await openai_complete_if_cache(
                    s.ingest_model,
                    prompt,
                    system_prompt=system_prompt,
                    history_messages=history_messages or [],
                    **kwargs,
                )

            embed = EmbeddingFunc(
                embedding_dim=s.embedding_dim,
                max_token_size=8192,
                func=partial(openai_embed.func, model=s.embedding_model),
                model_name=s.embedding_model,
            )
            rag = LightRAG(
                working_dir=str(s.lightrag_dir),
                llm_model_func=llm,
                llm_model_name=s.ingest_model,
                embedding_func=embed,
                llm_model_max_async=int(os.getenv("LIGHTRAG_MAX_ASYNC", "8")),
                max_parallel_insert=int(os.getenv("LIGHTRAG_PARALLEL_INSERT", "4")),
                entity_extract_max_gleaning=int(os.getenv("LIGHTRAG_GLEANING", "0")),
                addon_params={"language": "English", "entity_types_guidance": ENTITY_GUIDANCE},
            )
            await rag.initialize_storages()
            try:
                from lightrag.kg.shared_storage import initialize_pipeline_status

                await initialize_pipeline_status()
            except Exception:  # newer versions initialise it inside initialize_storages
                pass
            self._rag = rag
            return rag

    async def close(self) -> None:
        if self._rag is not None:
            await self._rag.finalize_storages()
            self._rag = None

    # ------------------------------------------------------------- write
    async def indexed_ids(self) -> set[str]:
        rag = await self.rag()
        try:
            from lightrag.base import DocStatus

            done = await rag.doc_status.get_docs_by_statuses([DocStatus.PROCESSED])
            return {getattr(d, "file_path", None) or k for k, d in done.items()}
        except Exception:  # pragma: no cover - storage API differences
            return set()

    async def insert_versions(self, versions: list[Version]) -> list[str]:
        rag = await self.rag()
        if not versions:
            return []
        texts = [_header(v) + (v.text or "") for v in versions]
        ids = [v.vid for v in versions]
        await self._clear_unfinished(ids)
        await rag.ainsert(texts, ids=ids, file_paths=ids)
        return ids

    async def _clear_unfinished(self, ids: list[str]) -> None:
        """Drop failed/partial entries so LightRAG reprocesses them instead of flagging duplicates."""
        rag = await self.rag()
        try:
            existing = await rag.doc_status.get_by_ids(ids)
        except Exception:  # pragma: no cover - storage API differences
            return
        for vid, rec in zip(ids, existing, strict=False):
            if not rec:
                continue
            status = rec.get("status") if isinstance(rec, dict) else getattr(rec, "status", None)
            if str(getattr(status, "value", status)).lower() != "processed":
                log.info("LightRAG: clearing unfinished entry %s (%s)", vid, status)
                await rag.adelete_by_doc_id(vid)

    async def delete(self, vid: str) -> None:
        rag = await self.rag()
        await rag.adelete_by_doc_id(vid)

    # ------------------------------------------------------------- read
    async def retrieve(
        self, query: str, mode: str = "mix", top_k: int = 30, chunk_top_k: int = 20
    ) -> dict[str, Any]:
        from lightrag import QueryParam

        rag = await self.rag()
        param = QueryParam(
            mode=mode,
            top_k=top_k,
            chunk_top_k=chunk_top_k,
            enable_rerank=False,
            include_references=True,
        )
        result = await rag.aquery_data(query, param=param)
        return result.get("data", {}) if isinstance(result, dict) else {}


def split_vids(file_path: str | None) -> list[str]:
    """LightRAG joins several source paths with '<SEP>'."""
    if not file_path:
        return []
    return [p.strip() for p in file_path.split("<SEP>") if p.strip()]


async def build_index(store: Store, batch: int = 8, limit: int | None = None) -> int:
    """Insert every live version not yet indexed (resumable)."""
    idx = GraphIndex()
    try:
        done = await idx.indexed_ids()
        todo = [
            v
            for v in store.all_versions(include_text=True)
            if v.vid not in done
            and not v.deleted_on
            and not v.copy_of  # byte-identical copies are served from the store
            and (v.text or "").strip()
        ]
        if limit:
            todo = todo[:limit]
        log.info("LightRAG: %d versions already indexed, %d to insert", len(done), len(todo))
        for i in range(0, len(todo), batch):
            chunk = todo[i : i + batch]
            await idx.insert_versions(chunk)
            log.info("LightRAG: inserted %d/%d", min(i + batch, len(todo)), len(todo))
        return len(todo)
    finally:
        await idx.close()
