"""RAGPipeline implementation for embedding-free SAG2 multi-hop retrieval."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional

from deeptutor.runtime.home import get_runtime_data_root
from deeptutor.services.file_io import atomic_write_text
from deeptutor.services.rag.index_versioning import (
    META_FILENAME,
    list_kb_versions,
    resolve_storage_dir_for_rebuild,
)
from deeptutor.services.rag.kb_paths import resolve_kb_dir

from .config import PROVIDER, SAG2Config
from .judge_expand import DecisionCallable, search_judge_expand
from .lexical_store import SUPPORTED_EXTENSIONS, SAG2LexicalStore

DEFAULT_KB_BASE_DIR = str(get_runtime_data_root() / "knowledge_bases")


class SAG2Pipeline:
    """Embedding-free, zero-ingest-LLM Search-Judge-Expand RAG pipeline."""

    supports_document_scope = True

    def __init__(
        self,
        kb_base_dir: Optional[str] = None,
        *,
        config: SAG2Config | None = None,
        decision_fn: DecisionCallable | None = None,
        **_: Any,
    ) -> None:
        self.kb_base_dir = Path(kb_base_dir or DEFAULT_KB_BASE_DIR)
        self.config = config or SAG2Config.from_env()
        self._decision_fn = decision_fn

    def _kb_dir(self, kb_name: str) -> Path:
        return resolve_kb_dir(self.kb_base_dir, kb_name)

    def _find_existing_storage_dir(self, kb_name: str) -> Path | None:
        kb_dir = self._kb_dir(kb_name)
        for entry in list_kb_versions(kb_dir):
            if (
                str(entry.get("provider") or "").lower() == PROVIDER
                or str(entry.get("signature") or "").lower() == PROVIDER
            ):
                storage_path = entry.get("storage_path")
                if storage_path:
                    return Path(str(storage_path))
        return None

    def _allocate_new_storage_dir(self, kb_name: str) -> Path:
        kb_dir = self._kb_dir(kb_name)
        version_dir = resolve_storage_dir_for_rebuild(kb_dir, None)
        meta_path = version_dir / META_FILENAME
        atomic_write_text(
            meta_path,
            json.dumps(
                {
                    "version": version_dir.name,
                    "provider": PROVIDER,
                    "signature": PROVIDER,
                    "model": "embedding-free-bm25",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
        )
        return version_dir

    async def initialize(self, kb_name: str, file_paths: List[str], **kwargs: Any) -> bool:
        """Build a fresh SAG2 lexical index for ``kb_name`` from ``file_paths``."""
        storage_dir = self._allocate_new_storage_dir(kb_name)
        store = SAG2LexicalStore(storage_dir)
        await asyncio.to_thread(
            store.upsert_files,
            file_paths,
            passage_chars=self.config.passage_chars,
            passage_overlap=self.config.passage_overlap,
        )
        return True

    async def add_documents(self, kb_name: str, file_paths: List[str], **kwargs: Any) -> bool:
        """Incrementally upsert ``file_paths`` into ``kb_name``'s SAG2 index."""
        storage_dir = self._find_existing_storage_dir(kb_name) or self._allocate_new_storage_dir(
            kb_name
        )
        store = SAG2LexicalStore(storage_dir)
        await asyncio.to_thread(
            store.upsert_files,
            file_paths,
            passage_chars=self.config.passage_chars,
            passage_overlap=self.config.passage_overlap,
        )
        return True

    async def sync_folder(
        self,
        kb_name: str,
        folder_path: str | Path,
        *,
        recursive: bool = True,
    ) -> dict[str, int]:
        """Incrementally sync all supported documents under ``folder_path``."""
        root = Path(folder_path).expanduser().resolve()
        if not root.is_dir():
            return {"indexed": 0, "skipped": 0, "doc_count": 0, "passage_count": 0}
        iterator = root.rglob("*") if recursive else root.glob("*")
        files = [
            p
            for p in sorted(iterator)
            if p.is_file()
            and not any(part.startswith(".") for part in p.relative_to(root).parts)
            and p.suffix.lower() in SUPPORTED_EXTENSIONS
        ]
        storage_dir = self._find_existing_storage_dir(kb_name) or self._allocate_new_storage_dir(
            kb_name
        )
        store = SAG2LexicalStore(storage_dir)
        return await asyncio.to_thread(
            store.upsert_files,
            files,
            passage_chars=self.config.passage_chars,
            passage_overlap=self.config.passage_overlap,
            document_key_fn=lambda p: p.relative_to(root).as_posix(),
        )

    async def search(
        self,
        query: str,
        kb_name: str,
        *,
        mode: str | None = None,
        document_keys: Sequence[str] | None = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Retrieve grounded multi-hop passages for ``query`` from ``kb_name``."""
        storage_dir = self._find_existing_storage_dir(kb_name)
        if storage_dir is None:
            return {
                "query": query,
                "answer": "",
                "content": "",
                "sources": [],
                "provider": PROVIDER,
                "sag2": {"hops": 0, "retrieved": 0},
            }
        store = SAG2LexicalStore(storage_dir)
        effective_config = (
            SAG2Config(
                mode=mode,
                initial_top_k=self.config.initial_top_k,
                final_top_k=self.config.final_top_k,
                max_hops=self.config.max_hops,
                max_bridge_terms=self.config.max_bridge_terms,
                passage_chars=self.config.passage_chars,
                passage_overlap=self.config.passage_overlap,
                decision_endpoint=self.config.decision_endpoint,
                decision_model=self.config.decision_model,
                decision_api_key=self.config.decision_api_key,
            )
            if mode
            else self.config
        )
        decision_fn = kwargs.get("decision_fn", self._decision_fn)
        sources, meta = await search_judge_expand(
            store,
            query,
            config=effective_config,
            document_keys=document_keys,
            decision_fn=decision_fn,
        )
        joined = "\n\n---\n\n".join(
            f"[{item['file_name']} @ {item['locator']}]\n{item['content']}" for item in sources
        )
        return {
            "query": query,
            "answer": joined,
            "content": joined,
            "sources": sources,
            "provider": PROVIDER,
            "sag2": meta,
        }

    async def delete(self, kb_name: str, **kwargs: Any) -> bool:
        """Delete ``kb_name``'s SAG2 storage directory if present."""
        storage_dir = self._find_existing_storage_dir(kb_name)
        if storage_dir is not None and storage_dir.exists():
            shutil.rmtree(storage_dir, ignore_errors=True)
        return True
