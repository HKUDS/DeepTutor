"""Read-only RAG provider for mounted MCP sources."""

from __future__ import annotations

import asyncio
import logging

from deeptutor.runtime.home import get_runtime_data_root
from deeptutor.services.rag.provider_binding import load_kb_config_entry

from .adapters import ADAPTERS
from .source import SourceError, resolve

logger = logging.getLogger(__name__)


class MCPPipeline:
    def __init__(self, kb_base_dir=None, **kwargs):
        self.kb_base_dir = kb_base_dir or get_runtime_data_root() / "knowledge_bases"

    async def search(self, query: str, kb_name: str, **kwargs) -> dict:
        result = dict(query=query, provider="mcp", content="", sources=[])
        try:
            entry = load_kb_config_entry(self.kb_base_dir, kb_name)
            binding = entry.get("mcp") or {}
            source = resolve(binding.get("source", ""))
            repo = binding.get("repository", "")
            if entry.get("type") != "mcp" or source.binding(repo) != binding:
                raise SourceError("MCP owner or source changed. Reconnect this knowledge base.")
            async with asyncio.timeout(60):
                live = await source.connect()
                chunks = await ADAPTERS[source.catalog](live, repo, query)
            text = "\n\n---\n\n".join(c["content"] for c in chunks)
            return dict(result, answer=text, content=text, sources=chunks)
        except SourceError as exc:
            return dict(result, error_type="retrieval_error", answer=str(exc))
        except TimeoutError:
            return dict(result, error_type="timeout", answer="MCP retrieval timed out.")
        except Exception:
            logger.warning("MCP retrieval failed for %s", kb_name)
            return dict(result, error_type="retrieval_error", answer="MCP retrieval failed.")

    async def initialize(self, kb_name, file_paths, **kwargs):
        raise RuntimeError("MCP knowledge bases are read-only.")

    add_documents = initialize

    async def delete(self, kb_name, **kwargs):
        return True
