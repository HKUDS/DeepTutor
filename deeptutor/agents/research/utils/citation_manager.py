#!/usr/bin/env python
"""
CitationManager - Citation management system
Responsible for extracting citation information from tool calls and managing citation JSON files
"""

import asyncio
import copy
from datetime import datetime
import html
import json
from pathlib import Path
import threading
from typing import Any

from deeptutor.services.file_io import atomic_write_json
from deeptutor.services.path_service import get_path_service
from deeptutor.utils.json_parser import parse_json_response

_RAG_SOURCE_FIELDS = ("chunks", "documents", "sources", "context", "retrieved_docs")


def _is_rag_tool(tool_type: str) -> bool:
    return tool_type in ("rag", "rag_naive", "rag_hybrid") or tool_type.startswith(
        ("pageindex_cloud_", "pageindex_oss_")
    )


def _as_text(value: Any) -> str:
    """Normalize optional source metadata without leaking ``None`` values."""
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def _clean_str(value: Any) -> str:
    """Return a stripped string when *value* is ``str``, otherwise ``""``."""
    return value.strip() if isinstance(value, str) else ""


def _rag_source_payload(answer_data: Any) -> tuple[list[Any], str]:
    """Normalize the object- and list-shaped payloads returned by RAG tools."""
    if isinstance(answer_data, list):
        return answer_data, ""
    if not isinstance(answer_data, dict):
        return [], ""

    kb_name = _clean_str(answer_data.get("kb_name"))
    for field_name in _RAG_SOURCE_FIELDS:
        value = answer_data.get(field_name)
        if isinstance(value, list):
            return value, kb_name
    return [], kb_name


def _rag_source_info(document: Any, index: int) -> dict[str, Any]:
    """Convert one heterogeneous RAG result into stable citation metadata."""
    if isinstance(document, str):
        text = document.strip()
        return {"content_preview": text[:200]} if text else {}
    if not isinstance(document, dict):
        return {}

    title = _clean_str(document.get("title")) or _clean_str(document.get("doc_title"))
    content = (
        _clean_str(document.get("content"))
        or _clean_str(document.get("text"))
        or _clean_str(document.get("snippet"))
    )
    source_file = (
        _clean_str(document.get("source"))
        or _clean_str(document.get("file_path"))
        or _clean_str(document.get("filename"))
    )
    if not (title or source_file or content):
        return {}
    return {
        "title": title,
        "content_preview": content[:200],
        "source_file": source_file,
        "page": document.get("page", document.get("page_number", "")),
        "chunk_id": document.get("chunk_id", document.get("id", index)),
        "score": document.get("score", document.get("similarity", "")),
    }


class CitationManager:
    """Citation manager with global ID management"""

    def __init__(self, research_id: str, cache_dir: Path | None = None):
        """
        Initialize citation manager

        Args:
            research_id: Research task ID
            cache_dir: Cache directory path, if None uses default path
        """
        self.research_id = research_id
        if cache_dir is None:
            cache_dir = get_path_service().get_task_workspace("deep_research", research_id)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self.citations_file = self.cache_dir / "citations.json"
        self._citations: dict[str, dict[str, Any]] = {}

        # Global citation ID counters
        self._plan_counter = 0  # For PLAN-XX format (planning stage)
        self._block_counters: dict[str, int] = {}  # For CIT-X-XX format (research stage)

        # Reference number mapping (citation_id -> ref_number for in-text citations)
        self._ref_number_map: dict[str, int] = {}

        # Lock for in-memory state updates in parallel mode
        self._lock = asyncio.Lock()
        # Serializes async disk flushes and coalesces concurrent writes
        self._save_lock = asyncio.Lock()
        # Serializes actual file writes across worker/sync threads
        self._write_lock = threading.Lock()
        self._state_version = 0
        self._last_written_version = 0
        self._latest_snapshot: tuple[int, dict[str, Any]] | None = None

        self._load_citations()

    def generate_plan_citation_id(self) -> str:
        """
        Generate a new citation ID for planning stage (PLAN-XX format)

        Returns:
            Citation ID in PLAN-XX format
        """
        self._plan_counter += 1
        return f"PLAN-{self._plan_counter:02d}"

    def generate_research_citation_id(self, block_id: str) -> str:
        """
        Generate a new citation ID for research stage (CIT-X-XX format)

        Args:
            block_id: Block ID (e.g., "block_3")

        Returns:
            Citation ID in CIT-X-XX format
        """
        # Extract block number from block_id
        block_num = 0
        try:
            if block_id and "_" in block_id:
                block_num = int(block_id.split("_")[1])
        except (ValueError, IndexError):
            block_num = 0

        # Increment counter for this block
        block_key = str(block_num)
        if block_key not in self._block_counters:
            self._block_counters[block_key] = 0
        self._block_counters[block_key] += 1

        return f"CIT-{block_num}-{self._block_counters[block_key]:02d}"

    def get_next_citation_id(self, stage: str = "research", block_id: str = "") -> str:
        """
        Get the next available citation ID

        Args:
            stage: "planning" or "research"
            block_id: Block ID (required for research stage)

        Returns:
            Next available citation ID
        """
        if stage == "planning":
            return self.generate_plan_citation_id()
        return self.generate_research_citation_id(block_id)

    def citation_exists(self, citation_id: str) -> bool:
        """
        Check if a citation ID already exists

        Args:
            citation_id: Citation ID to check

        Returns:
            True if citation exists, False otherwise
        """
        return citation_id in self._citations

    def _load_citations(self):
        """Load citation information from JSON file and restore counters"""
        if self.citations_file.exists():
            try:
                with open(self.citations_file, encoding="utf-8") as f:
                    data = json.load(f)
                    self._citations = data.get("citations", {})

                    # Try to restore counters from saved state first
                    counters = data.get("counters", {})
                    if counters:
                        self._plan_counter = counters.get("plan_counter", 0)
                        self._block_counters = counters.get("block_counters", {})
                    else:
                        # Fallback: restore counters from existing citations
                        self._restore_counters_from_citations()
            except Exception as e:
                print(f"⚠️ Failed to load citation file: {e}")
                self._citations = {}
        else:
            self._citations = {}

    def _restore_counters_from_citations(self):
        """Restore citation counters from existing citations to avoid ID conflicts"""
        for citation_id in self._citations.keys():
            if citation_id.startswith("PLAN-"):
                try:
                    num = int(citation_id.replace("PLAN-", ""))
                    self._plan_counter = max(self._plan_counter, num)
                except ValueError:
                    pass
            elif citation_id.startswith("CIT-"):
                try:
                    parts = citation_id.replace("CIT-", "").split("-")
                    if len(parts) == 2:
                        block_num = parts[0]
                        seq_num = int(parts[1])
                        if block_num not in self._block_counters:
                            self._block_counters[block_num] = 0
                        self._block_counters[block_num] = max(
                            self._block_counters[block_num], seq_num
                        )
                except (ValueError, IndexError):
                    pass

    def _build_citations_payload(self) -> dict[str, Any]:
        """Build a detached snapshot of current citation state for disk persistence."""
        return {
            "research_id": self.research_id,
            "updated_at": datetime.now().isoformat(),
            "citations": copy.deepcopy(self._citations),
            "counters": {
                "plan_counter": self._plan_counter,
                "block_counters": dict(self._block_counters),
            },
        }

    def _publish_snapshot(self) -> bool:
        """Build and publish a detached versioned snapshot of current state."""
        try:
            payload = self._build_citations_payload()
        except Exception as e:
            print(f"⚠️ Failed to save citation file: {e}")
            return False
        self._state_version += 1
        self._latest_snapshot = (self._state_version, payload)
        return True

    def _drain_snapshots_sync(self) -> bool:
        """Atomically persist pending snapshots without regressing newer saves."""
        with self._write_lock:
            while True:
                snapshot = self._latest_snapshot
                if snapshot is None:
                    return True
                version, payload = snapshot
                if version <= self._last_written_version:
                    return True
                try:
                    atomic_write_json(self.citations_file, payload)
                    self._last_written_version = version
                except Exception as e:
                    print(f"⚠️ Failed to save citation file: {e}")
                    return False

    def _save_citations(self) -> None:
        """Save citation information to JSON file atomically."""
        if not self._publish_snapshot():
            return
        self._drain_snapshots_sync()

    async def _save_citations_async(self) -> None:
        """Persist the latest citation snapshot off the event loop thread."""
        async with self._save_lock:
            while True:
                async with self._lock:
                    if self._last_written_version >= self._state_version:
                        return
                written = await asyncio.to_thread(self._drain_snapshots_sync)
                if not written:
                    return

    def validate_citation_references(self, text: str) -> dict[str, Any]:
        """
        Validate citation references in text and identify invalid ones

        Args:
            text: Text containing citation references like [[CIT-X-XX]]

        Returns:
            Dictionary with validation results:
            {
                "valid_citations": [...],
                "invalid_citations": [...],
                "is_valid": bool
            }
        """
        import re

        # Find all citation references in the text
        pattern = r"\[\[([A-Z]+-\d+-?\d*)\]\]"
        found_refs = re.findall(pattern, text)

        valid = []
        invalid = []

        for ref in found_refs:
            if self.citation_exists(ref):
                valid.append(ref)
            else:
                invalid.append(ref)

        return {
            "valid_citations": valid,
            "invalid_citations": invalid,
            "is_valid": len(invalid) == 0,
            "total_found": len(found_refs),
        }

    def fix_invalid_citations(self, text: str) -> str:
        """
        Remove or mark invalid citation references in text

        Args:
            text: Text containing citation references

        Returns:
            Text with invalid citations removed or marked
        """
        import re

        pattern = r"\[\[([A-Z]+-\d+-?\d*)\]\]\(#ref-[a-z]+-\d+-?\d*\)"

        def replace_invalid(match):
            citation_id = match.group(1)
            if self.citation_exists(citation_id):
                return match.group(0)  # Keep valid citations
            return ""  # Remove invalid citations

        return re.sub(pattern, replace_invalid, text)

    def _record_citation(
        self,
        citation_id: str,
        tool_type: str,
        tool_trace: Any,
        raw_answer: str,
        tool_metadata: dict[str, Any] | None = None,
    ) -> bool:
        """Extract and store citation metadata in memory without touching disk."""
        try:
            tool_type_lower = tool_type.lower()

            if _is_rag_tool(tool_type_lower):
                citation_info = self._extract_rag_citation(
                    citation_id, tool_type, raw_answer, tool_trace, tool_metadata
                )
            elif tool_type_lower == "web_search":
                citation_info = self._extract_web_citation(
                    citation_id, tool_type, raw_answer, tool_trace, tool_metadata
                )
            elif tool_type_lower == "paper_search":
                citation_info = self._extract_paper_citation(
                    citation_id, tool_type, raw_answer, tool_trace, tool_metadata
                )
            elif tool_type_lower == "exec":
                citation_info = self._extract_code_citation(citation_id, tool_type, tool_trace)
            else:
                # Unknown tool type, use generic format
                citation_info = self._extract_generic_citation(citation_id, tool_type, tool_trace)

            if citation_info:
                self._citations[citation_id] = citation_info
                # A late block can change the numbers of earlier results too.
                self._ref_number_map = {}
                return True
            return False
        except Exception as e:
            print(f"⚠️ Failed to add citation (citation_id={citation_id}): {e}")
            return False

    def add_citation(
        self,
        citation_id: str,
        tool_type: str,
        tool_trace: Any,
        raw_answer: str,  # Raw answer JSON string
        tool_metadata: dict[str, Any] | None = None,
    ) -> bool:
        """
        Add citation information

        Args:
            citation_id: Citation ID
            tool_type: Tool type
            tool_trace: ToolTrace object
            raw_answer: Raw answer (JSON string)
            tool_metadata: Structured ToolResult.metadata for this call, when
                available. Extractors prefer this over reparsing ``raw_answer``
                because tool messages now carry the textual answer rather than
                a JSON payload.

        Returns:
            Whether addition was successful
        """
        if not self._record_citation(citation_id, tool_type, tool_trace, raw_answer, tool_metadata):
            return False
        self._save_citations()
        return True

    def summarize_metadata_sources(
        self,
        tool_type: str,
        tool_metadata: dict[str, Any] | None,
    ) -> str:
        """Build a compact deterministic summary from structured tool metadata
        without mutating ``tool_metadata`` or registering a citation.

        Uses the exact same source extractors as :meth:`add_citation`, returning
        ``""`` when no valid sources exist for *tool_type*.
        """
        if not isinstance(tool_metadata, dict):
            return ""
        tool_lower = (tool_type or "").lower()
        fragments: list[str] = []
        if tool_lower == "web_search":
            for source in self._extract_web_sources("", tool_metadata)[:3]:
                parts = [p for p in (source["title"], source["snippet"], source["url"]) if p]
                if parts:
                    fragments.append(" — ".join(parts))
        elif _is_rag_tool(tool_lower):
            sources, _kb_name = self._extract_rag_sources("", tool_metadata)
            for source in sources[:3]:
                display = source.get("title") or source.get("source_file") or ""
                excerpt = source.get("content_preview") or ""
                parts = [p for p in (display, excerpt) if p]
                if parts:
                    fragments.append(" — ".join(parts))
        elif tool_lower == "paper_search":
            for paper in self._extract_paper_sources("", tool_metadata)[:3]:
                link = paper["url"] or paper["arxiv_id"]
                parts = [p for p in (paper["title"], paper["abstract"], link) if p]
                if parts:
                    fragments.append(" — ".join(parts))
        return "; ".join(fragments)[:600].strip()

    @staticmethod
    def _extract_rag_sources(
        raw_answer: str,
        tool_metadata: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], str]:
        source_documents, kb_name = _rag_source_payload(tool_metadata)
        if not source_documents and raw_answer:
            documents, answer_kb_name = _rag_source_payload(parse_json_response(raw_answer))
            source_documents = documents
            kb_name = kb_name or answer_kb_name
        sources: list[dict[str, Any]] = []
        for index, document in enumerate(source_documents):
            source_info = _rag_source_info(document, index)
            if source_info:
                sources.append(source_info)
                if len(sources) >= 5:
                    break
        return sources, kb_name

    @staticmethod
    def _extract_web_sources(
        raw_answer: str,
        tool_metadata: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        web_fields = ("citations", "results", "web_results", "search_results", "urls")
        candidate_lists: list[Any] = []
        if isinstance(tool_metadata, dict):
            for field_name in web_fields:
                value = tool_metadata.get(field_name)
                if isinstance(value, list) and value:
                    candidate_lists.append(value)
                    break

        if not candidate_lists and raw_answer:
            try:
                answer_data = parse_json_response(raw_answer)
                if isinstance(answer_data, dict):
                    for field_name in web_fields:
                        value = answer_data.get(field_name)
                        if isinstance(value, list) and value:
                            candidate_lists.append(value)
                            break
            except (json.JSONDecodeError, Exception):
                pass

        web_sources: list[dict[str, Any]] = []
        for result_list in candidate_lists:
            for result in result_list:
                if not isinstance(result, dict):
                    continue
                url = _clean_str(result.get("url")) or _clean_str(result.get("link"))
                if not url:
                    continue
                snippet = _clean_str(result.get("snippet")) or _clean_str(result.get("description"))
                web_sources.append(
                    {
                        "title": _clean_str(result.get("title")),
                        "url": url,
                        "snippet": snippet[:200],
                        "domain": _clean_str(result.get("domain")),
                    }
                )
        return web_sources

    @staticmethod
    def _extract_paper_sources(
        raw_answer: str,
        tool_metadata: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        papers: list[Any] = []
        if isinstance(tool_metadata, dict):
            meta_papers = tool_metadata.get("papers")
            if isinstance(meta_papers, list):
                papers = meta_papers
        if not papers and raw_answer:
            answer_data = parse_json_response(raw_answer)
            if isinstance(answer_data, dict):
                papers = answer_data.get("papers", []) or []

        processed_papers: list[dict[str, Any]] = []
        for paper in papers:
            if not isinstance(paper, dict):
                continue
            title = _clean_str(paper.get("title"))
            if not title:
                continue
            raw_authors = paper.get("authors")
            authors = (
                [a.strip() for a in raw_authors if isinstance(a, str) and a.strip()]
                if isinstance(raw_authors, list)
                else []
            )
            author_str = ", ".join(authors[:3])
            if len(authors) > 3:
                author_str += " et al."
            processed_papers.append(
                {
                    "title": title,
                    "authors": author_str,
                    "authors_list": authors,
                    "year": paper.get("year", ""),
                    "url": _clean_str(paper.get("url")),
                    "arxiv_id": _clean_str(paper.get("arxiv_id")),
                    "abstract": _clean_str(paper.get("abstract"))[:300],
                    "doi": _clean_str(paper.get("doi")),
                    "venue": _clean_str(paper.get("venue")) or _clean_str(paper.get("journal")),
                }
            )
            if len(processed_papers) >= 5:
                break
        return processed_papers

    def _extract_rag_citation(
        self,
        citation_id: str,
        tool_type: str,
        raw_answer: str,
        tool_trace: Any,
        tool_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Extract citation information for RAG retrieval with source documents.

        Prefers the structured ``ToolResult.metadata`` for the same reason
        :meth:`_extract_web_citation` does: ``raw_answer`` is the textual
        answer surfaced to the LLM, not a JSON payload, so parsing it usually
        yields no sources at all. Every RAG pipeline normalises what it
        retrieved into ``metadata["sources"]`` (see ``tools/builtin``), which
        is already the shape ``_rag_source_payload`` reads.
        """
        citation_info = {
            "citation_id": citation_id,
            "tool_type": tool_type,
            "query": tool_trace.query,
            "summary": tool_trace.summary,
            "timestamp": tool_trace.timestamp,
            "sources": [],  # List of source documents
        }

        try:
            sources, kb_name = self._extract_rag_sources(raw_answer, tool_metadata)
            citation_info["kb_name"] = kb_name
            citation_info["sources"] = sources
            citation_info["total_sources"] = len(sources)
        except Exception as e:
            # If parsing fails, still return basic citation info
            print(f"⚠️ Failed to parse RAG source info: {e}")

        return citation_info

    def _extract_web_citation(
        self,
        citation_id: str,
        tool_type: str,
        raw_answer: str,
        tool_trace: Any,
        tool_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Extract citation information for web search with URLs.

        Prefers the structured ``ToolResult.metadata`` (which carries the
        provider's ``citations``/``results`` list) because ``raw_answer`` is
        the textual answer surfaced to the LLM, not a JSON payload.
        """
        citation_info = {
            "citation_id": citation_id,
            "tool_type": tool_type,
            "query": tool_trace.query,
            "summary": tool_trace.summary,
            "timestamp": tool_trace.timestamp,
            "web_sources": [],
        }

        web_sources = self._extract_web_sources(raw_answer, tool_metadata)
        citation_info["web_sources"] = web_sources
        citation_info["total_sources"] = len(web_sources)
        return citation_info

    def _extract_paper_citation(
        self,
        citation_id: str,
        tool_type: str,
        raw_answer: str,
        tool_trace: Any,
        tool_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Extract citation information for paper search - supports multiple papers.

        Prefers ``tool_metadata['papers']`` (set by ``PaperSearchToolWrapper``)
        because the tool message ``content`` is a markdown listing rather than
        a JSON payload.
        """
        citation_info = {
            "citation_id": citation_id,
            "tool_type": tool_type,
            "query": tool_trace.query,
            "summary": tool_trace.summary,
            "timestamp": tool_trace.timestamp,
            "papers": [],
        }

        try:
            processed_papers = self._extract_paper_sources(raw_answer, tool_metadata)
            if not processed_papers:
                return citation_info

            citation_info["papers"] = processed_papers
            citation_info["total_papers"] = len(processed_papers)

            primary = processed_papers[0]
            citation_info["title"] = primary["title"]
            citation_info["authors"] = primary["authors"]
            citation_info["authors_list"] = primary["authors_list"]
            citation_info["year"] = primary["year"]
            citation_info["url"] = primary["url"]
            citation_info["arxiv_id"] = primary["arxiv_id"]

            return citation_info
        except Exception as e:
            print(f"⚠️ Failed to parse paper citation: {e}")
            # Still return the basic citation info
            return citation_info

    def _extract_code_citation(
        self, citation_id: str, tool_type: str, tool_trace: Any
    ) -> dict[str, Any]:
        """Extract citation information for code execution"""
        return {
            "citation_id": citation_id,
            "tool_type": tool_type,
            "query": tool_trace.query,  # Code content
            "summary": tool_trace.summary,
            "timestamp": tool_trace.timestamp,
        }

    def _extract_generic_citation(
        self, citation_id: str, tool_type: str, tool_trace: Any
    ) -> dict[str, Any]:
        """Extract generic citation information (unknown tool type)"""
        return {
            "citation_id": citation_id,
            "tool_type": tool_type,
            "query": tool_trace.query,
            "summary": tool_trace.summary,
            "timestamp": tool_trace.timestamp,
        }

    def get_citation(self, citation_id: str) -> dict[str, Any] | None:
        """Get citation information for specified citation ID"""
        return self._citations.get(citation_id)

    def get_all_citations(self) -> dict[str, dict[str, Any]]:
        """Get all citation information"""
        return self._citations.copy()

    def get_citations_file_path(self) -> Path:
        """Get citation JSON file path"""
        return self.citations_file

    def format_citation_for_report(self, citation_id: str) -> str | None:
        """Render a reference-list entry for ``citation_id`` as HTML.

        Output may include ``<em>``, ``<a>``, and ``<br>`` tags. All
        user-controlled fields are HTML-escaped inside this method so the
        caller can drop the result directly into the page without an extra
        escape pass.
        """
        citation = self.get_citation(citation_id)
        if not citation:
            return None

        tool_type = citation.get("tool_type", "").lower()

        if tool_type == "paper_search":
            return self._format_paper_search_apa(citation)

        if _is_rag_tool(tool_type):
            query = html.escape(str(citation.get("query", "")))
            kb_name = citation.get("kb_name", "")
            sources = citation.get("sources", []) or []

            parts = [f"RAG: {query}"]
            if kb_name:
                parts.append(f"[KB: {html.escape(str(kb_name))}]")
            source_titles = [
                html.escape(str(s.get("title") or s.get("source_file") or ""))
                for s in sources[:3]
                if s
            ]
            source_titles = [t for t in source_titles if t]
            if source_titles:
                parts.append(f"[Sources: {', '.join(source_titles)}]")
            return " ".join(parts)

        if tool_type == "web_search":
            return self._format_web_search_with_links(citation)

        tool_type_display = {"exec": "Code Execution"}.get(tool_type, tool_type)
        query = html.escape(str(citation.get("query", "")))
        return f"{html.escape(str(tool_type_display))}: {query}"

    def _format_paper_search_apa(self, citation: dict[str, Any]) -> str | None:
        """Render each paper in a paper_search citation as a separate APA-style
        entry, joined by ``<br>``.

        APA pattern used: ``Authors (Year). *Title*. arXiv. <url>``. Fields
        that are missing are skipped without leaving stray punctuation.
        """
        papers: list[dict[str, Any]] = list(citation.get("papers") or [])
        if not papers:
            # Fallback for citations that only carry top-level fields.
            fallback = {
                "title": citation.get("title", ""),
                "authors": citation.get("authors", ""),
                "year": citation.get("year", ""),
                "url": citation.get("url", ""),
                "arxiv_id": citation.get("arxiv_id", ""),
            }
            if any(fallback.values()):
                papers = [fallback]
        entries: list[str] = []
        for paper in papers:
            entry = self._format_one_apa(paper)
            if entry:
                entries.append(entry)
        if not entries:
            return None
        return "<br>".join(entries)

    @staticmethod
    def _format_one_apa(paper: dict[str, Any]) -> str | None:
        authors_raw = paper.get("authors") or paper.get("authors_list") or ""
        if isinstance(authors_raw, list):
            authors = ", ".join(str(a) for a in authors_raw[:3] if a)
            if len(authors_raw) > 3:
                authors += " et al."
        else:
            authors = str(authors_raw).strip()
        year = str(paper.get("year") or "").strip()
        title = str(paper.get("title") or "").strip()
        url = str(paper.get("url") or "").strip()
        arxiv_id = str(paper.get("arxiv_id") or "").strip()
        if not (title or authors):
            return None
        if not url and arxiv_id:
            url = f"https://arxiv.org/abs/{arxiv_id}"

        pieces: list[str] = []
        if authors:
            pieces.append(html.escape(authors))
        if year:
            pieces.append(f"({html.escape(year)}).")
        elif pieces:
            pieces[-1] = pieces[-1] + "."
        if title:
            pieces.append(f"<em>{html.escape(title)}</em>.")
        pieces.append("arXiv.")
        if url:
            safe_url = html.escape(url, quote=True)
            pieces.append(f'<a href="{safe_url}">{html.escape(url)}</a>')
        return " ".join(pieces)

    @staticmethod
    def _format_web_search_with_links(citation: dict[str, Any]) -> str:
        query = str(citation.get("query") or "").strip()
        web_sources = citation.get("web_sources") or []
        head = "Web Search"
        if query:
            head = f"Web Search: {html.escape(query)}"
        link_items: list[str] = []
        for source in web_sources:
            url = str(source.get("url") or "").strip()
            if not url:
                continue
            safe_url = html.escape(url, quote=True)
            title = str(source.get("title") or "").strip() or url
            link_items.append(f'<a href="{safe_url}">{html.escape(title)}</a>')
        if not link_items:
            return head
        return head + "<br>" + "<br>".join(link_items)

    # ========== Reference Number Mapping Methods ==========

    def _get_citation_dedup_key(self, citation: dict, paper: dict = None) -> str:
        """
        Generate unique key for citation deduplication

        Deduplication is ONLY applied to paper_search citations where the same paper
        (title + first author) is cited multiple times. All other citation types
        get unique ref_numbers based on their citation_id.

        Args:
            citation: The citation dict
            paper: Optional paper dict for paper_search citations

        Returns:
            Unique string key for deduplication
        """
        tool_type = citation.get("tool_type", "").lower()
        citation_id = citation.get("citation_id", "")

        if tool_type == "paper_search" and paper:
            # For papers: use title + first author (normalized) - allow dedup for same paper
            title = paper.get("title", "").lower().strip()
            authors = paper.get("authors", "").lower().strip()
            # Extract first author if multiple
            first_author = authors.split(",")[0].strip() if authors else ""
            if title:  # Only dedup if we have a title
                return f"paper:{title}|{first_author}"
            # No title? Use citation_id to ensure unique
            return f"unique:{citation_id}"
        elif tool_type == "paper_search":
            # Fallback for paper_search without paper dict
            title = citation.get("title", "").lower().strip()
            authors = citation.get("authors", "").lower().strip()
            first_author = authors.split(",")[0].strip() if authors else ""
            if title:  # Only dedup if we have a title
                return f"paper:{title}|{first_author}"
            return f"unique:{citation_id}"
        else:
            # For RAG/web_search/etc: each citation gets unique ref_number
            # Use citation_id to ensure each citation is unique
            return f"unique:{citation_id}"

    def _extract_citation_sort_key(self, citation_id: str) -> tuple:
        """
        Extract numeric sort key from citation ID for ordering

        Args:
            citation_id: Citation ID (e.g., "PLAN-01", "CIT-1-02")

        Returns:
            Tuple for sorting (stage, block_num, seq_num)
        """
        try:
            if citation_id.startswith("PLAN-"):
                # PLAN-XX format: put at the beginning
                num = int(citation_id.replace("PLAN-", ""))
                return (0, 0, num)
            # CIT-X-XX format
            parts = citation_id.replace("CIT-", "").split("-")
            if len(parts) == 2:
                return (1, int(parts[0]), int(parts[1]))
        except (ValueError, IndexError):
            pass
        return (999, 999, 999)

    def build_ref_number_map(self) -> dict[str, int]:
        """
        Build citation_id to reference number mapping with deduplication.
        This is the single source of truth for ref_number assignment.

        Returns:
            Dictionary mapping citation_id to reference number (1-based)
        """
        if not self._citations:
            self._ref_number_map = {}
            return self._ref_number_map

        # Sort all citation IDs by their numeric parts
        sorted_citation_ids = sorted(self._citations.keys(), key=self._extract_citation_sort_key)

        # Track seen dedup keys and their assigned ref_numbers
        seen_keys: dict[str, int] = {}
        ref_idx = 0
        ref_map: dict[str, int] = {}

        for citation_id in sorted_citation_ids:
            citation = self._citations.get(citation_id)
            if not citation:
                continue

            tool_type = citation.get("tool_type", "").lower()

            if tool_type == "paper_search":
                # paper_search may have multiple papers - each paper gets a separate ref_number
                papers = citation.get("papers", [])
                if papers:
                    for paper_idx, paper in enumerate(papers):
                        # Check for duplicate using dedup key
                        dedup_key = self._get_citation_dedup_key(citation, paper)

                        if dedup_key in seen_keys:
                            # Map to existing ref_number
                            existing_ref = seen_keys[dedup_key]
                            if paper_idx == 0:
                                ref_map[citation_id] = existing_ref
                            ref_map[f"{citation_id}-{paper_idx + 1}"] = existing_ref
                        else:
                            # New unique citation
                            ref_idx += 1
                            seen_keys[dedup_key] = ref_idx
                            if paper_idx == 0:
                                ref_map[citation_id] = ref_idx
                            ref_map[f"{citation_id}-{paper_idx + 1}"] = ref_idx
                else:
                    # Paper search without papers array
                    dedup_key = self._get_citation_dedup_key(citation)
                    if dedup_key in seen_keys:
                        ref_map[citation_id] = seen_keys[dedup_key]
                    else:
                        ref_idx += 1
                        seen_keys[dedup_key] = ref_idx
                        ref_map[citation_id] = ref_idx
            else:
                # Non-paper citations
                dedup_key = self._get_citation_dedup_key(citation)
                if dedup_key in seen_keys:
                    ref_map[citation_id] = seen_keys[dedup_key]
                else:
                    ref_idx += 1
                    seen_keys[dedup_key] = ref_idx
                    ref_map[citation_id] = ref_idx

        self._ref_number_map = ref_map
        return ref_map

    def get_ref_number(self, citation_id: str) -> int:
        """
        Get the reference number for a citation ID.
        If the map hasn't been built yet, build it first.

        Args:
            citation_id: Citation ID

        Returns:
            Reference number (1-based), or 0 if not found
        """
        if not self._ref_number_map:
            self.build_ref_number_map()
        return self._ref_number_map.get(citation_id, 0)

    def get_ref_number_map(self) -> dict[str, int]:
        """
        Get the full reference number map.
        If the map hasn't been built yet, build it first.

        Returns:
            Dictionary mapping citation_id to reference number
        """
        if not self._ref_number_map:
            self.build_ref_number_map()
        return self._ref_number_map.copy()

    # ========== Async thread-safe methods for parallel mode ==========

    async def generate_plan_citation_id_async(self) -> str:
        """
        Thread-safe async version of generate_plan_citation_id for parallel mode

        Returns:
            Citation ID in PLAN-XX format
        """
        async with self._lock:
            return self.generate_plan_citation_id()

    async def generate_research_citation_id_async(self, block_id: str) -> str:
        """
        Thread-safe async version of generate_research_citation_id for parallel mode

        Args:
            block_id: Block ID (e.g., "block_3")

        Returns:
            Citation ID in CIT-X-XX format
        """
        async with self._lock:
            return self.generate_research_citation_id(block_id)

    async def get_next_citation_id_async(self, stage: str = "research", block_id: str = "") -> str:
        """
        Thread-safe async version of get_next_citation_id for parallel mode

        Args:
            stage: "planning" or "research"
            block_id: Block ID (required for research stage)

        Returns:
            Next available citation ID
        """
        async with self._lock:
            return self.get_next_citation_id(stage, block_id)

    async def add_citation_async(
        self,
        citation_id: str,
        tool_type: str,
        tool_trace: Any,
        raw_answer: str,
        tool_metadata: dict[str, Any] | None = None,
    ) -> bool:
        """Thread-safe async version of :meth:`add_citation`."""
        async with self._lock:
            if not self._record_citation(
                citation_id, tool_type, tool_trace, raw_answer, tool_metadata
            ):
                return False
            if not self._publish_snapshot():
                return True
        await self._save_citations_async()
        return True


__all__ = ["CitationManager"]
