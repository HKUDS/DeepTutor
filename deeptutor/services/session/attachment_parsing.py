"""Chat attachment delivery metadata and configured PDF parsing."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Iterable
from hashlib import file_digest
import logging
from os import linesep
from pathlib import Path
import re
from typing import Any

from deeptutor.services.config.runtime_settings import get_chat_attachment_limits
from deeptutor.services.storage import AttachmentStore
from deeptutor.utils.document_images import find_markers

from .source_inventory import source_preview

logger = logging.getLogger(__name__)
_PDF_PAGE_HEADER = re.compile(r"--- Page (\d+) ---")


def _stored_pdf_digest(path: Path) -> str | None:
    from deeptutor.utils.document_validator import DocumentValidator

    try:
        if path.stat().st_size <= DocumentValidator.MAX_FILE_SIZE:
            with path.open("rb") as source:
                return file_digest(source, "sha256").hexdigest()
    except OSError:
        pass  # Let the configured parser handle unreadable or missing files.
    return None


def attachment_delivery_metadata(
    records: Iterable[dict[str, Any]], *, chat: bool
) -> dict[str, Any]:
    """Move final counts into user metadata, without copying source text or parser errors."""
    files = []
    for record in records:
        delivery = record.pop("_delivery", None)
        if delivery is None:
            continue
        if chat:
            # Quota notices and image annotations are not source characters.
            source = record.get("extracted_text", "")[: delivery["chars"]]
            _, delivery["preview_chars"] = source_preview(source)
        files.append(delivery)
    return {"attachment_delivery": files} if files else {}


async def parse_chat_pdf_attachments(
    records: Iterable[dict[str, Any]],
    *,
    attachment_store: AttachmentStore,
    session_id: str,
    document_texts: Iterable[str],
    on_progress: Callable[[str, str, str], None] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Resolve active-engine Markdown for each chat PDF and update model context."""
    updated = [dict(record) for record in records]
    contexts = list(document_texts)
    if not any(str(record.get("filename") or "").lower().endswith(".pdf") for record in updated):
        return updated, contexts
    from deeptutor.modules.catalog import require_module

    require_module("parsing")
    from deeptutor.services.parsing import get_parse_service

    limits = get_chat_attachment_limits()
    total_chars = sum(
        int(record.get("extracted_chars") or 0)
        for record in updated
        if not str(record.get("filename") or "").lower().endswith(".pdf")
    )

    # Native extraction emits one block per document in upload order. Two
    # PDFs may share a name, so consume each original slot at most once.
    slots: dict[str, deque[int]] = {}
    for record in updated:
        native_markdown = record.pop("_native_pdf_markdown", None)
        filename = str(record.get("filename") or "")
        if not filename.lower().endswith(".pdf"):
            continue
        fallback_text = str(record.get("extracted_text") or "").strip()
        delivery = record["_delivery"] = dict(
            record.get("_delivery")
            or {
                "filename": filename,
                "chars": len(fallback_text),
                "images": 0,
                "skipped_images": 0,
            }
        )
        remaining = limits.max_chars_total - total_chars
        cap = max(0, min(limits.max_chars_per_doc, remaining))
        limit_reason = "turn_limit" if remaining < limits.max_chars_per_doc else "document_limit"
        attachment_id = str(record.get("id") or "")
        if on_progress:
            on_progress(attachment_id, "submitting", "Submitting to the configured document parser")
        path = attachment_store.resolve_path(
            session_id=session_id,
            attachment_id=str(record.get("id") or ""),
            filename=filename,
        )
        error = ""
        text = ""
        if delivery.get("reason") == "size_limit":
            error = "attachment size limit exceeded"
        elif not cap:
            error = "total extracted-text quota exceeded"
        elif path is None:
            error = "stored attachment could not be found for configured parsing"
        else:
            try:
                parser = get_parse_service()
                if (
                    native_markdown
                    and parser.active_engine().strip().lower() == "text_only"
                    and await asyncio.to_thread(_stored_pdf_digest, path) == native_markdown[0]
                ):
                    if on_progress:
                        on_progress(attachment_id, "parsing", "Reusing extracted PDF text")
                    # Match the configured parser's text-mode write and read.
                    text = (
                        native_markdown[1]
                        .replace("\n", linesep)
                        .replace("\r\n", "\n")
                        .replace("\r", "\n")
                        .strip()
                    )
                else:
                    parsed = await asyncio.to_thread(
                        parser.parse,
                        path,
                        on_output=lambda message: (
                            on_progress(attachment_id, "parsing", message) if on_progress else None
                        ),
                    )
                    text = str(parsed.markdown or "").strip()
                if on_progress:
                    on_progress(attachment_id, "retrieving", "Retrieving parsed document result")
                if not text:
                    error = "configured parser produced no content"
            except Exception as exc:
                logger.info("Configured parser failed for chat PDF %s: %s", filename, exc)
                error = str(exc)
        if text:
            delivery.pop("reason", None)
            delivery["original_chars"] = len(text)
            source_cap = cap
            image_locations = _pdf_image_locations(fallback_text, text)
            if image_locations:
                # Reserve room for the original page-to-image mapping even if
                # the configured parser's Markdown fills the text quota.
                note = "\n\n[Embedded image locations in original PDF]"
                for location in image_locations:
                    if len(note) + 1 + len(location) > cap:
                        break
                    note += "\n" + location
                if note != "\n\n[Embedded image locations in original PDF]":
                    source_cap -= len(note)
                    text = text[:source_cap] + note
                else:
                    text = text[:cap]
            elif len(text) > cap:
                text = text[:cap] + f"... (truncated, {len(text)} chars total; chat quota hit)"
            delivery["chars"] = min(delivery["original_chars"], source_cap)
            if delivery["chars"] < delivery["original_chars"]:
                delivery["reason"] = limit_reason
            record["extracted_text"] = text
            record["extracted_chars"] = len(text)
            record.pop("extraction_error", None)
            record.pop("parser_error", None)
            total_chars += len(text)
            phase = "completed"
            detail = "Document parsing completed"
        elif fallback_text and cap:
            # A configured cloud/local engine can be temporarily unavailable.
            # Preserve usable native text rather than turning a readable PDF
            # into a failed attachment; the parser error remains observable.
            # Earlier PDFs can grow when parsed, leaving less room for this fallback.
            delivery["fallback"] = True
            delivery.setdefault("original_chars", len(fallback_text))
            available = min(len(fallback_text), delivery["chars"])
            delivery["chars"] = min(available, cap)
            text = fallback_text
            if available > cap:
                delivery["reason"] = limit_reason
                text = (
                    fallback_text[:cap]
                    + f"... (truncated, {delivery['original_chars']} chars total; chat quota hit)"
                )
            record["extracted_text"] = text
            record["extracted_chars"] = len(text)
            record.pop("extraction_error", None)
            record["parser_error"] = error
            total_chars += len(text)
            phase = "fallback"
            detail = f"Configured parser failed; using local PDF text: {error}"
        else:
            delivery["chars"] = 0
            if delivery.get("reason") != "size_limit":
                delivery["reason"] = "turn_limit" if not cap else "unreadable"
            record["extracted_text"] = ""
            record["extracted_chars"] = 0
            record["extraction_error"] = error
            phase = "failed"
            detail = f"Document parsing failed: {error}"

        header = f"[File: {filename}]"
        if filename not in slots:
            # Native skip and error notices sit inside the file header.
            prefixes = (
                header + "\n",
                f"[File: {filename} — skipped:",
                f"[File: {filename} — could not be read:",
            )
            slots[filename] = deque(
                i for i, context in enumerate(contexts) if context.startswith(prefixes)
            )
        replacement = (
            f"{header}\n{text}" if text else f"[File: {filename} - could not be read: {error}]"
        )
        if slots[filename]:
            contexts[slots[filename].popleft()] = replacement
        else:
            contexts.append(replacement)
        if on_progress:
            on_progress(
                attachment_id,
                phase,
                detail,
            )
    return updated, contexts


def _pdf_image_locations(native_text: str, parsed_text: str) -> list[str]:
    """Keep native PDF page markers for images omitted by configured parsers."""
    page_number: str | None = None
    locations: list[str] = []
    for line in native_text.splitlines():
        stripped = line.strip()
        page = _PDF_PAGE_HEADER.fullmatch(stripped)
        if page:
            page_number = page.group(1)
        elif page_number:
            for index, name in find_markers(stripped):
                location = f"--- Page {page_number} ---\n[图片 {index}: {name}]"
                if location not in parsed_text and location not in locations:
                    locations.append(location)
    return locations
