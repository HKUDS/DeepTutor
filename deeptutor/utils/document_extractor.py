"""Document text extraction for chat attachments.

Bytes-in, text-out. Used by the chat turn runtime to inline the text of
user-dropped files into the ``effective_user_message`` sent to the LLM.

Four format families:
  * **Binary Office** (.pdf / .docx / .xlsx / .pptx) — parsed with pymupdf /
    python-docx / openpyxl / python-pptx.
  * **EPUB** (.epub) — ZIP of XHTML documents; text is pulled in the OPF
    spine reading order using only the standard library.
  * **ZIP** (.zip, chat attachments only) — a digest of what the archive holds;
    see :mod:`deeptutor.utils.archive_digest`.
  * **Text-like** (plain text, Markdown, source code, JSON, XML, CSV, …) —
    the extension set is imported from ``FileTypeRouter.TEXT_EXTENSIONS`` so
    the chat composer accepts every format the knowledge-base pipeline
    already ingests. Decoded with the same multi-encoding fallback chain.

Design mirrors ``nanobot/nanobot/utils/document.py`` but accepts attachment
bytes directly.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
import io
import logging
from pathlib import Path, PurePosixPath
import posixpath
import re
from typing import Any
from urllib.parse import unquote
import zipfile

from deeptutor.utils.archive_digest import describe_zip
from deeptutor.utils.document_images import (
    EmbeddedImage,
    build_marker,
    docx_paragraphs,
    extract_docx_rich,
    extract_pdf_images,
    extract_pptx_rich,
    image_index_from_name,
    ordered_pptx_slide_members,
    render_docx_text,
)
from deeptutor.utils.file_types import FileTypeRouter

logger = logging.getLogger(__name__)

# Optional parser libraries are resolved on first use.  The public-ish module
# names remain overrideable because downstream deployments and tests use
# ``None`` to force the pure-OOXML fallback.
_NOT_LOADED = object()
fitz: Any = _NOT_LOADED
PdfReader: Any = _NOT_LOADED
_PypdfNotDecryptedError: Any = _NOT_LOADED
DocxDocument: Any = _NOT_LOADED
load_workbook: Any = _NOT_LOADED
PptxPresentation: Any = _NOT_LOADED


_OFFICE_EXTENSIONS: frozenset[str] = frozenset(FileTypeRouter.PARSER_EXTENSIONS)
# Text-like formats are sourced from the KB file router so chat and KB stay
# in sync. Adding a new code / config extension in one place propagates here.
TEXT_LIKE_EXTENSIONS: frozenset[str] = frozenset(FileTypeRouter.TEXT_EXTENSIONS)
SUPPORTED_DOC_EXTENSIONS: frozenset[str] = _OFFICE_EXTENSIONS | TEXT_LIKE_EXTENSIONS

# Built-in defaults, kept as module constants for callers that pass explicit
# budgets (the KB text_only engine, tests). The chat turn path resolves the
# effective values from system.json via ``_current_limits()`` on every call,
# so the /settings/attachments page applies without a restart.
MAX_DOC_BYTES = 20 * 1024 * 1024
MAX_TOTAL_DOC_BYTES = 25 * 1024 * 1024
MAX_EXTRACTED_CHARS_PER_DOC = 200_000
MAX_EXTRACTED_CHARS_TOTAL = 150_000

# Embedded images harvested from document attachments are emitted as extra
# image-type records and injected into the LLM request. Per-document caps live
# in ``document_images``; these bound what one chat turn may carry in total so
# a deck of image-heavy slides cannot balloon the request payload without end.
MAX_EMBEDDED_IMAGES_PER_TURN = 16
MAX_EMBEDDED_IMAGE_BYTES_PER_TURN = 12 * 1024 * 1024


def _current_limits() -> tuple[int, int, int, int]:
    """(max_file_bytes, max_total_bytes, max_chars_per_doc, max_chars_total).

    Falls back to the module defaults when the settings layer is unavailable
    (e.g. unit tests running without a data directory).
    """
    try:
        from deeptutor.services.config.runtime_settings import get_chat_attachment_limits

        limits = get_chat_attachment_limits()
        return (
            limits.max_file_bytes,
            limits.max_total_bytes,
            limits.max_chars_per_doc,
            limits.max_chars_total,
        )
    except Exception:  # pragma: no cover - defensive fallback
        return (
            MAX_DOC_BYTES,
            MAX_TOTAL_DOC_BYTES,
            MAX_EXTRACTED_CHARS_PER_DOC,
            MAX_EXTRACTED_CHARS_TOTAL,
        )


_PDF_MAGIC = b"%PDF-"
_OOXML_MAGIC = b"PK\x03\x04"

_EPUB_CONTENT_EXTENSIONS: frozenset[str] = frozenset({".xhtml", ".html", ".htm"})
#: Where an EPUB declares its package document, relative to the book root.
_EPUB_CONTAINER_PATH = "META-INF/container.xml"
_EPUB_MAX_MEMBERS = 4096
_EPUB_MAX_MEMBER_BYTES = 20 * 1024 * 1024
_EPUB_MAX_TOTAL_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
_EPUB_MAX_COMPRESSION_RATIO = 200.0
_EPUB_BLOCK_TAGS: frozenset[str] = frozenset(
    {
        "p",
        "div",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "blockquote",
        "td",
        "th",
        "tr",
        "table",
        "section",
        "article",
        "header",
        "footer",
        "aside",
        "figure",
        "figcaption",
        "dd",
        "dt",
        "dl",
        "hr",
    }
)


class DocumentExtractionError(Exception):
    """Base class for extraction failures. ``str(exc)`` is user-friendly."""

    def __init__(self, message: str, filename: str = "") -> None:
        super().__init__(message)
        self.filename = filename


class UnsupportedDocumentError(DocumentExtractionError):
    pass


class CorruptDocumentError(DocumentExtractionError):
    pass


class EmptyDocumentError(DocumentExtractionError):
    pass


class DocumentTooLargeError(DocumentExtractionError):
    pass


@dataclass(frozen=True, slots=True)
class EpubSpineUnit:
    """One EPUB spine document in package reading order.

    ``href`` is the normalised archive-member path. Keeping the source address
    next to its extracted text lets a faithful browser rendition and the
    server's numeric locator space refer to the same chapter.
    """

    href: str
    text: str
    title: str = ""


@dataclass(frozen=True, slots=True)
class EpubOutlineItem:
    """One EPUB navigation entry resolved to a spine locator."""

    locator: int
    title: str
    level: int = 1
    source_href: str = ""
    source_anchor: str = ""


def is_document_extension(filename: str) -> bool:
    return _ext(filename) in SUPPORTED_DOC_EXTENSIONS


def _ext(filename: str) -> str:
    return PurePosixPath(filename or "").suffix.lower()


def _limit_document(text: str, original: int, per_doc: int, remaining: int | None = None) -> str:
    # A saved prefix may be shorter than the original. Calculate the intermediate
    # length independently, even if the turn cut through the per-document notice.
    kept = min(original, per_doc)
    notice = f"... (truncated, {original} chars total)" if original > kept else ""
    length = kept + len(notice)
    body = text[:kept] + notice
    if remaining is not None and length > remaining:
        return body[:remaining] + f"... (truncated, {length} chars total; turn quota hit)"
    return body


_TURN_NOTICE = re.compile(r"\.\.\. \(truncated, (\d{1,20}) chars total; turn quota hit\)\Z")


def _limit_replayed_text(
    text: str, saved: dict | None, per_doc: int, remaining: int, *, is_archive: bool
) -> str:
    if is_archive:
        # describe_zip clips the preview itself, without a per-document notice.
        # Only the turn limit can add a suffix to a stored ZIP preview.
        original = len(text)
        if saved:
            original = saved["original"]
            remaining = min(remaining, saved["remaining"])
        elif (turn := _TURN_NOTICE.search(text)) and int(turn[1]) > turn.start():
            original = int(turn[1])
            remaining = min(remaining, turn.start())
        return _limit_document(text, min(original, per_doc), per_doc, remaining)

    if saved:
        # Rebuild notices under today's limits whenever the saved prefix is
        # sufficient. Otherwise retain the limit that cut off the source text.
        needed = min(saved["original"], per_doc, remaining)
        if needed > min(saved["per_doc"], saved["remaining"]):
            if saved["per_doc"] <= saved["remaining"]:
                per_doc = saved["per_doc"]
            else:
                remaining = saved["remaining"]
        body = _limit_document(text, saved["original"], per_doc, remaining)
        return body + text[saved["image_offset"] :]

    # Legacy rows have only the rendered text. Separate the two possible
    # image notices before looking for either stage of truncation.
    body = re.sub(
        r"\n\[\d+ embedded images from this file are attached to this message; "
        r"their numbers match the \[图片 N\] markers in this text\]\Z",
        "",
        text,
    )
    body = re.sub(
        r"\n\[\d+ more embedded images in this file not attached \(count/size limit\)\]\Z", "", body
    )
    images = text[len(body) :]
    turn = _TURN_NOTICE.search(body)
    if turn and int(turn[1]) > turn.start():
        # The turn cut may have removed part of the earlier notice, including
        # the source length. Preserve the known intermediate count.
        prefix = body[: turn.start()]
        suffix = prefix[per_doc:]
        marker = "... (truncated, "
        if not (marker.startswith(suffix) or suffix.startswith(marker)):
            return _limit_document(prefix, int(turn[1]), per_doc, remaining) + images
        return prefix[:remaining] + turn.group() + images
    notice = re.search(r"\.\.\. \(truncated, (\d{1,20}) chars total\)\Z", body)
    if notice and int(notice[1]) > notice.start():
        return (
            _limit_document(
                body[: notice.start()], int(notice[1]), min(per_doc, notice.start()), remaining
            )
            + images
        )
    return _limit_document(body, len(body), per_doc, remaining) + images


def _check_magic(ext: str, data: bytes, filename: str) -> None:
    """Validate file header to catch extension spoofing.

    Only binary formats have well-known magic prefixes. Text-like extensions
    (code, markup, config, …) are decoded directly; a mislabeled binary blob
    either decodes as garbage or fails at decode time, which is fine.
    """
    if ext == ".pdf":
        if not data.startswith(_PDF_MAGIC):
            raise CorruptDocumentError(
                f"{filename} does not look like a PDF (bad header)", filename=filename
            )
    elif ext in {".docx", ".xlsx", ".pptx"}:
        if not data.startswith(_OOXML_MAGIC):
            raise CorruptDocumentError(
                f"{filename} does not look like a valid Office file (bad header)",
                filename=filename,
            )
    elif ext == ".epub":
        if not data.startswith(_OOXML_MAGIC):
            raise CorruptDocumentError(
                f"{filename} does not look like a valid EPUB (bad header)",
                filename=filename,
            )


def extract_text_from_bytes(
    filename: str,
    data: bytes,
    *,
    max_bytes: int | None = MAX_DOC_BYTES,
    max_chars: int | None = MAX_EXTRACTED_CHARS_PER_DOC,
) -> str:
    """Extract text from a single document's raw bytes.

    Raises a ``DocumentExtractionError`` subclass on failure. Successful
    output is truncated to ``max_chars`` with a notice when ``max_chars`` is
    not ``None``. ``max_bytes`` is configurable so the KB indexer can reuse
    the same parsers with its larger upload policy while chat keeps the
    stricter per-turn limit.
    """
    text, _ = _extract_document(filename, data, max_bytes=max_bytes, max_chars=max_chars)
    return text


def _extract_document(
    filename: str, data: bytes, *, max_bytes: int | None, max_chars: int | None
) -> tuple[str, tuple[EmbeddedImage, ...] | None]:
    if not data:
        raise EmptyDocumentError(f"{filename} is empty", filename=filename)
    if max_bytes is not None and len(data) > max_bytes:
        raise DocumentTooLargeError(
            f"{filename} exceeds the {max_bytes // (1024 * 1024)} MB per-file limit",
            filename=filename,
        )

    ext = _ext(filename)
    if ext not in SUPPORTED_DOC_EXTENSIONS:
        raise UnsupportedDocumentError(
            f"{filename} has unsupported extension '{ext}'", filename=filename
        )

    _check_magic(ext, data, filename)

    images = None
    if ext == ".pdf":
        text, images = _extract_pdf(data, filename)
    elif ext == ".docx":
        text = _extract_docx(data, filename)
    elif ext == ".xlsx":
        text = _extract_xlsx(data, filename)
    elif ext == ".pptx":
        text = _extract_pptx(data, filename)
    elif ext == ".epub":
        text = _extract_epub(data, filename)
    elif ext in TEXT_LIKE_EXTENSIONS:
        text = _extract_text_like(data, filename)
    else:  # pragma: no cover - guarded above
        raise UnsupportedDocumentError(f"{filename}: unreachable", filename=filename)

    if not text.strip():
        raise EmptyDocumentError(f"{filename}: no extractable text", filename=filename)
    return (_limit_document(text, len(text), max_chars) if max_chars is not None else text), images


def _extract_zip(
    filename: str, data: bytes, *, max_bytes: int, max_chars: int
) -> tuple[str, tuple[EmbeddedImage, ...]]:
    if len(data) > max_bytes:
        raise DocumentTooLargeError(
            f"{filename} exceeds the {max_bytes // (1024 * 1024)} MB per-file limit",
            filename=filename,
        )
    try:
        return describe_zip(data, max_chars=max_chars), ()
    except zipfile.BadZipFile as exc:
        raise CorruptDocumentError(
            f"{filename} is not a readable ZIP archive ({exc})", filename=filename
        ) from exc


def extract_text_from_path(
    file_path: str | Path,
    *,
    filename_hint: str | None = None,
    max_bytes: int | None = MAX_DOC_BYTES,
    max_chars: int | None = MAX_EXTRACTED_CHARS_PER_DOC,
) -> str:
    """Extract text from a path, optionally using a logical filename.

    Immutable workspace snapshots use content hashes as their physical names.
    ``filename_hint`` preserves the original extension so format routing never
    depends on that private storage detail.
    """
    path = Path(file_path)
    return extract_text_from_bytes(
        filename_hint or path.name,
        path.read_bytes(),
        max_bytes=max_bytes,
        max_chars=max_chars,
    )


async def extract_text_from_path_isolated(
    file_path: str | Path,
    *,
    filename_hint: str | None = None,
    max_bytes: int | None = MAX_DOC_BYTES,
    max_chars: int | None = MAX_EXTRACTED_CHARS_PER_DOC,
    timeout: float = 120.0,
) -> str:
    """Extract in a short-lived spawn process and preserve public errors."""

    from deeptutor.runtime.isolated_worker import (
        IsolatedWorkerError,
        run_in_isolated_process,
    )

    path = Path(file_path)
    try:
        result = await run_in_isolated_process(
            "deeptutor.runtime.worker_tasks:extract_document_text",
            str(path),
            timeout=timeout,
            kwargs={
                "filename_hint": filename_hint,
                "max_bytes": max_bytes,
                "max_chars": max_chars,
            },
        )
    except IsolatedWorkerError as exc:
        error_types: dict[str, type[DocumentExtractionError]] = {
            cls.__name__: cls
            for cls in (
                DocumentExtractionError,
                UnsupportedDocumentError,
                CorruptDocumentError,
                EmptyDocumentError,
                DocumentTooLargeError,
            )
        }
        error_type = error_types.get(exc.remote_type)
        if error_type is not None:
            filename = str(exc.remote_attrs.get("filename") or filename_hint or path.name)
            raise error_type(str(exc), filename=filename) from exc
        if exc.remote_module == "builtins" and exc.remote_type in {
            "OSError",
            "FileNotFoundError",
            "PermissionError",
        }:
            raise OSError(str(exc)) from exc
        raise
    if not isinstance(result, str):
        raise DocumentExtractionError(
            f"{filename_hint or path.name}: isolated extractor returned invalid output",
            filename=filename_hint or path.name,
        )
    return result


def _extract_pdf(data: bytes, filename: str) -> tuple[str, tuple[EmbeddedImage, ...] | None]:
    global fitz, PdfReader, _PypdfNotDecryptedError
    if fitz is _NOT_LOADED:
        try:
            import fitz as fitz_module  # pymupdf

            fitz = fitz_module
        except ImportError:  # pragma: no cover
            fitz = None

    if fitz is not None:
        try:
            with fitz.open(stream=data, filetype="pdf") as doc:
                if doc.is_encrypted and not doc.authenticate(""):
                    raise CorruptDocumentError(
                        f"{filename} is encrypted and cannot be read", filename=filename
                    )
                pages = [
                    f"--- Page {i} ---\n{page.get_text() or ''}" for i, page in enumerate(doc, 1)
                ]
            pdf_images = extract_pdf_images(data)
            if pdf_images.collection.images:
                marker_by_page: dict[int, list[str]] = {}
                for page_number, indices in pdf_images.page_map:
                    marker_by_page[page_number] = [
                        build_marker(pdf_images.collection.images[index]) for index in indices
                    ]
                pages = [
                    page_text + ("\n" + "\n".join(marker_by_page[i]) if i in marker_by_page else "")
                    for i, page_text in enumerate(pages, 1)
                ]
                note = pdf_images.collection.summary_note()
                if note:
                    pages.append(note)
            return "\n\n".join(pages), pdf_images.collection.images
        except CorruptDocumentError:
            raise
        except Exception as exc:
            logger.warning("pymupdf failed on %s: %s — falling back to pypdf", filename, exc)

    if PdfReader is _NOT_LOADED:
        try:
            from pypdf import PdfReader as reader_type
            from pypdf.errors import FileNotDecryptedError

            PdfReader = reader_type
            _PypdfNotDecryptedError = FileNotDecryptedError
        except ImportError:  # pragma: no cover
            PdfReader = None
            _PypdfNotDecryptedError = Exception

    if PdfReader is None:
        raise CorruptDocumentError(
            f"{filename}: no PDF reader available (install pymupdf or pypdf)",
            filename=filename,
        )
    try:
        reader = PdfReader(io.BytesIO(data))
        if getattr(reader, "is_encrypted", False):
            raise CorruptDocumentError(
                f"{filename} is encrypted and cannot be read", filename=filename
            )
        pages = [
            f"--- Page {i} ---\n{page.extract_text() or ''}"
            for i, page in enumerate(reader.pages, 1)
        ]
        return "\n\n".join(pages), None
    except CorruptDocumentError:
        raise
    except _PypdfNotDecryptedError as exc:
        raise CorruptDocumentError(
            f"{filename} is encrypted and cannot be read", filename=filename
        ) from exc
    except Exception as exc:
        raise CorruptDocumentError(
            f"{filename}: failed to read PDF ({exc})", filename=filename
        ) from exc


def _extract_docx(
    data: bytes, filename: str, *, prepare_xml: Callable[[Any], None] | None = None
) -> str:
    """Body text with inline ``[图片 N: name]`` markers where images sit.

    The rich OOXML walk is primary: it sees table text that ``doc.paragraphs``
    misses, and it is the only variant that knows where the pictures are. The
    python-docx / raw-OOXML paths remain as fallbacks for documents the safe
    XML parser refuses.
    """
    try:
        rich = extract_docx_rich(data, prepare_xml=prepare_xml)
    except Exception as exc:
        rich = None
        logger.info("docx rich extraction failed on %s; falling back: %s", filename, exc)

    if rich is not None:
        text = "\n\n".join(rich.paragraphs)
        note = rich.collection.summary_note()
        if note:
            text = f"{text}\n\n{note}" if text else note
        if text.strip():
            return text

    global DocxDocument
    if DocxDocument is _NOT_LOADED:
        try:
            from docx import Document as document_type

            DocxDocument = document_type
        except ImportError:  # pragma: no cover
            DocxDocument = None

    primary_error: Exception | None = None
    primary_text = ""
    if DocxDocument is not None:
        try:
            doc = DocxDocument(io.BytesIO(data))
            paragraphs = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
            primary_text = "\n\n".join(paragraphs)
        except Exception as exc:
            primary_error = exc
            logger.info("python-docx failed on %s; falling back to raw OOXML: %s", filename, exc)

    fallback = _extract_docx_ooxml(data, filename, prepare_xml=prepare_xml)
    # The raw OOXML path shares the namespace-aware renderer used by rich
    # extraction, so it preserves native math and table content that
    # python-docx's ``Paragraph.text`` can silently flatten or omit. Prefer it
    # whenever it succeeds; length is not a correctness signal for equations.
    if fallback.strip():
        return fallback
    if primary_text.strip():
        return primary_text

    if DocxDocument is None:
        raise CorruptDocumentError(
            f"{filename}: python-docx not installed and OOXML fallback found no text",
            filename=filename,
        )
    if primary_error is not None:
        raise CorruptDocumentError(
            f"{filename}: failed to open DOCX ({primary_error})", filename=filename
        ) from primary_error
    return ""


def _extract_xlsx(data: bytes, filename: str) -> str:
    global load_workbook
    if load_workbook is _NOT_LOADED:
        try:
            from openpyxl import load_workbook as workbook_loader

            load_workbook = workbook_loader
        except ImportError:  # pragma: no cover
            load_workbook = None

    if load_workbook is None:
        return _extract_xlsx_ooxml(data, filename)
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        logger.info("openpyxl failed on %s; falling back to raw OOXML: %s", filename, exc)
        fallback = _extract_xlsx_ooxml(data, filename)
        if fallback.strip():
            return fallback
        raise CorruptDocumentError(
            f"{filename}: failed to open XLSX ({exc})", filename=filename
        ) from exc
    try:
        sheets: list[str] = []
        for ws in wb.worksheets:
            # Stream each row to its actual end. A stale sheet range can hide cells,
            # and padding every row to the widest one wastes the chat text budget.
            ws.reset_dimensions()
            rows: list[str] = []
            for row in ws.iter_rows(values_only=True):
                row_text = "\t".join(str(cell) if cell is not None else "" for cell in row)
                if row_text.strip():
                    rows.append(row_text)
            if rows:
                sheets.append(f"--- Sheet: {ws.title} ---\n" + "\n".join(rows))
        return "\n\n".join(sheets)
    finally:
        wb.close()


def _extract_pptx(data: bytes, filename: str) -> str:
    """Slide text with image markers, then the legacy text-only paths."""
    try:
        rich = extract_pptx_rich(data)
    except Exception as exc:
        rich = None
        logger.info("pptx rich extraction failed on %s; falling back: %s", filename, exc)

    if rich is not None and any(slide.strip() for slide in rich.slides):
        rich_slides = [
            f"--- Slide {index} ---\n{slide}".rstrip()
            for index, slide in enumerate(rich.slides, 1)
            if slide.strip()
        ]
        text = "\n\n".join(rich_slides)
        note = rich.collection.summary_note()
        if note:
            text += f"\n\n{note}"
        return text

    return "\n\n".join(
        f"--- Slide {index} ---\n{slide}"
        for index, slide in enumerate(extract_pptx_text_slides(data, filename), 1)
        if slide
    )


def extract_pptx_text_slides(data: bytes, filename: str) -> tuple[str, ...]:
    """Return plain text in slide order, with an entry even for a blank slide."""
    _check_magic(".pptx", data, filename)
    global PptxPresentation
    if PptxPresentation is _NOT_LOADED:
        try:
            from pptx import Presentation as presentation_type

            PptxPresentation = presentation_type
        except ImportError:  # pragma: no cover
            PptxPresentation = None

    if PptxPresentation is None:
        return _extract_pptx_ooxml(data, filename)
    try:
        prs = PptxPresentation(io.BytesIO(data))
    except Exception as exc:
        logger.info("python-pptx failed on %s; falling back to raw OOXML: %s", filename, exc)
        fallback = _extract_pptx_ooxml(data, filename)
        if any(fallback):
            return fallback
        raise CorruptDocumentError(
            f"{filename}: failed to open PPTX ({exc})", filename=filename
        ) from exc
    slides: list[str] = []
    for slide in prs.slides:
        slide_text: list[str] = []
        for shape in slide.shapes:
            _collect_pptx_shape_text(shape, slide_text)
        slides.append("\n".join(slide_text))
    return tuple(slides)


def _extract_text_like(data: bytes, filename: str) -> str:
    """Decode a plain-text / code / config / markup file.

    Uses the same encoding fallback chain as the KB pipeline
    (``FileTypeRouter.decode_bytes``) so a GBK-encoded Python file or a
    UTF-8-BOM Markdown works the same way in both places.
    """
    try:
        return FileTypeRouter.decode_bytes(data)
    except Exception as exc:  # pragma: no cover - decode_bytes never raises
        raise CorruptDocumentError(
            f"{filename}: failed to decode text ({exc})", filename=filename
        ) from exc


def _epub_parse_member(zf: zipfile.ZipFile, member: str, filename: str) -> Any | None:
    """Parse one XML/XHTML member, returning ``None`` when unreadable.

    Real-world EPUBs occasionally ship sloppy XHTML (undeclared entities,
    stray tags); a single bad chapter must not sink the whole book, so parse
    failures are logged and skipped instead of raising.
    """
    try:
        return _parse_xml_member(zf, member, filename)
    except CorruptDocumentError as exc:
        logger.warning("EPUB %s: skipping unparseable member %s (%s)", filename, member, exc)
        return None


class _EpubText:
    """Normalize prose separately so whitespace inside <pre> survives inline markup."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._blocks: list[str] = []
        self._preformatted = False

    def append(self, text: str) -> None:
        self._parts.append(text)

    def set_preformatted(self, enabled: bool) -> None:
        if enabled != self._preformatted:
            self._flush()
            self._preformatted = enabled

    def _flush(self) -> None:
        if self._preformatted:
            raw = "".join(self._parts).replace("\r\n", "\n").replace("\r", "\n")
            block = raw.removeprefix("\n").removesuffix("\n")
        else:
            block = _normalize_epub_text(self._parts)
        if block:
            self._blocks.append(block)
        self._parts.clear()

    def finish(self) -> str:
        self._flush()
        return "\n".join(self._blocks)


class _EpubHTMLTextParser(HTMLParser):
    """Best-effort text renderer for EPUB chapters that are not valid XML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts = _EpubText()
        self._ignored_depth = 0
        self._in_head = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        tag = tag.lower()
        if tag == "head":
            self._in_head = True
        elif self._in_head and tag not in {
            "base",
            "link",
            "meta",
            "noscript",
            "script",
            "style",
            "template",
            "title",
        }:
            # HTML can omit </head> and even the opening <body>.
            self._in_head = False
        if tag in {"script", "style"}:
            self._ignored_depth += 1
        elif not self._ignored_depth and tag == "pre":
            self.parts.set_preformatted(True)
        elif not self._ignored_depth and tag == "br":
            self.parts.append("\n")
        elif not self._ignored_depth and tag in _EPUB_BLOCK_TAGS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "head":
            self._in_head = False
        elif tag in {"script", "style"} and self._ignored_depth:
            self._ignored_depth -= 1
        elif not self._ignored_depth and tag == "pre":
            self.parts.set_preformatted(False)
        elif not self._ignored_depth and tag in _EPUB_BLOCK_TAGS:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored_depth and not self._in_head:
            self.parts.append(data)


def _epub_render_text(element: Any, parts: _EpubText) -> None:
    """Append the text of one XHTML element and its subtree to ``parts``.

    Element text is emitted before its children and each child's tail after
    it, preserving the document's word spacing. Block-level tags contribute a
    paragraph break on both sides, so a nested block does not run into its
    parent's text; ``script``/``style`` subtrees are dropped entirely.
    """
    tag = _local_name(element.tag) if isinstance(element.tag, str) else ""
    if tag in {"head", "script", "style"}:
        return
    if tag == "pre":
        parts.set_preformatted(True)
    elif tag in _EPUB_BLOCK_TAGS:
        parts.append("\n\n")
    if element.text:
        parts.append(element.text)
    if tag == "br":
        parts.append("\n")
    for child in element:
        _epub_render_text(child, parts)
        if child.tail:
            parts.append(child.tail)
    if tag == "pre":
        parts.set_preformatted(False)
    elif tag in _EPUB_BLOCK_TAGS:
        parts.append("\n\n")


def _epub_xhtml_text(root: Any) -> str:
    """Render one XHTML document as plain text with paragraph breaks.

    Keeps the source whitespace of text nodes (XHTML carries its own word
    spacing) and collapses prose lines afterwards, so ``<b>world</b>.`` stays
    ``world.`` instead of gaining a stray space.
    """
    parts = _EpubText()
    _epub_render_text(root, parts)
    return parts.finish()


def _normalize_epub_text(parts: Iterable[str]) -> str:
    raw = "".join(parts)
    lines = [re.sub(r"\s+", " ", line).strip() for line in raw.split("\n")]
    return "\n".join(line for line in lines if line)


def _epub_chapter_text(zf: zipfile.ZipFile, member: str, filename: str) -> str:
    """Render a chapter as XHTML, falling back to tolerant HTML parsing."""
    try:
        root = _parse_xml_member(zf, member, filename)
    except CorruptDocumentError as exc:
        try:
            raw = zf.read(member)
            parser = _EpubHTMLTextParser()
            parser.feed(FileTypeRouter.decode_bytes(raw))
            parser.close()
        except Exception:
            logger.warning("EPUB %s: skipping unparseable member %s", filename, member)
            return ""
        text = parser.parts.finish()
        if text:
            logger.info("EPUB %s: used tolerant HTML parser for %s (%s)", filename, member, exc)
        return text
    return _epub_xhtml_text(root) if root is not None else ""


def _epub_html_members(names: list[str]) -> list[str]:
    """Archive members that look like XHTML content, in archive order."""
    return [name for name in names if _ext(name) in _EPUB_CONTENT_EXTENSIONS]


def _epub_is_packaging_residue(name: str) -> bool:
    """Whether an archive member is packaging leftovers, not book content.

    macOS writes a ``__MACOSX/`` tree of AppleDouble resource forks (``._x``)
    alongside the real files. They carry the content file's extension while
    holding binary metadata, so a fallback that matches on extension alone
    reads them as chapters.
    """
    return any(part == "__MACOSX" or part.startswith(".") for part in name.split("/") if part)


def _epub_archive_member(path: str, name_set: set[str], archive_prefix: str = "") -> str:
    """Normalize a package-internal reference to an archive member name.

    OCF files live at the package root, so a root-absolute reference such as
    ``/OEBPS/ch1.xhtml`` names ``OEBPS/ch1.xhtml`` in an ordinary EPUB and
    ``Book/OEBPS/ch1.xhtml`` when the whole package has an archive wrapper.
    """
    member = posixpath.normpath(path)
    if member in name_set:
        return member
    rooted = member.lstrip("/")
    if member.startswith("/") and archive_prefix:
        wrapped = posixpath.join(archive_prefix, rooted)
        if wrapped in name_set:
            return wrapped
    if rooted in name_set:
        return rooted
    return member


def _epub_open_package(
    zf: zipfile.ZipFile,
    filename: str,
) -> tuple[list[str], str, str, Any | None]:
    """Locate an EPUB's package document: content members, OPF path, OPF root.

    The standard chain is ``META-INF/container.xml`` -> ``rootfile`` -> OPF.
    Finder's "Compress" wraps the selection in a folder, which puts that whole
    chain one level down; looking only at the archive root made every such
    book fall back to extension matching, losing spine order and picking up
    ``__MACOSX`` resource forks as chapters (#1447). Resolving the wrapper
    here keeps both readers of the package — spine and navigation — agreeing
    on where the book is.
    """
    names = [name for name in zf.namelist() if not _epub_is_packaging_residue(name)]
    container = next((name for name in names if name.endswith(_EPUB_CONTAINER_PATH)), "")
    if not container:
        return names, "", "", None
    prefix = container[: -len(_EPUB_CONTAINER_PATH)]

    container_root = _epub_parse_member(zf, container, filename)
    if container_root is None:
        return names, prefix, "", None

    rootfile = ""
    for node in container_root.iter():
        if _local_name(node.tag) == "rootfile":
            rootfile = node.get("full-path") or ""
            break
    opf_path = f"{prefix}{rootfile}" if rootfile else ""
    if not opf_path:
        return names, prefix, "", None
    opf_path = _epub_archive_member(opf_path, set(names))
    if opf_path not in set(names):
        return names, prefix, "", None

    return names, prefix, opf_path, _epub_parse_member(zf, opf_path, filename)


def _epub_content_files(zf: zipfile.ZipFile, filename: str) -> list[str]:
    """Resolve the XHTML content documents of an EPUB in reading order.

    Falls back to every HTML/XHTML member in archive order when package
    metadata is missing or unusable.
    """
    names, archive_prefix, opf_path, opf_root = _epub_open_package(zf, filename)
    name_set = set(names)
    if opf_root is None:
        return _epub_html_members(names)

    manifest: dict[str, str] = {}
    spine_ids: list[str] = []
    for node in opf_root.iter():
        name = _local_name(node.tag)
        if name == "item":
            item_id = node.get("id")
            href = node.get("href")
            if item_id and href:
                manifest[item_id] = href
        elif name == "itemref":
            idref = node.get("idref")
            if idref:
                spine_ids.append(idref)

    opf_dir = posixpath.dirname(opf_path)
    ordered: list[str] = []
    seen: set[str] = set()
    for idref in spine_ids:
        href = manifest.get(idref)
        if not href:
            continue
        member = _epub_archive_member(
            posixpath.join(opf_dir, unquote(href.split("#", 1)[0])),
            name_set,
            archive_prefix,
        )
        if member in name_set and member not in seen:
            ordered.append(member)
            seen.add(member)
    return ordered or _epub_html_members(names)


def _epub_element_text(node: Any) -> str:
    return re.sub(r"\s+", " ", "".join(node.itertext())).strip()


def _epub_package_navigation(
    zf: zipfile.ZipFile,
    filename: str,
    spine_members: list[str],
) -> list[EpubOutlineItem]:
    """Read EPUB3 nav or EPUB2 NCX entries and map them to spine locators."""
    names, archive_prefix, opf_path, opf_root = _epub_open_package(zf, filename)
    if opf_root is None:
        return []

    opf_dir = posixpath.dirname(opf_path)
    nav_member = ""
    ncx_member = ""
    spine_toc = ""
    manifest: dict[str, tuple[str, str]] = {}
    name_set = set(names)
    for node in opf_root.iter():
        name = _local_name(node.tag)
        if name == "item":
            item_id = str(node.get("id") or "")
            href = str(node.get("href") or "")
            properties = str(node.get("properties") or "")
            media_type = str(node.get("media-type") or "")
            if item_id and href:
                manifest[item_id] = (href, media_type)
                if "nav" in properties.split():
                    nav_member = _epub_archive_member(
                        posixpath.join(opf_dir, unquote(href.split("#", 1)[0])),
                        name_set,
                        archive_prefix,
                    )
        elif name == "spine":
            spine_toc = str(node.get("toc") or "")

    if spine_toc in manifest:
        href, media_type = manifest[spine_toc]
        if media_type == "application/x-dtbncx+xml" or href.lower().endswith(".ncx"):
            ncx_member = _epub_archive_member(
                posixpath.join(opf_dir, unquote(href.split("#", 1)[0])),
                name_set,
                archive_prefix,
            )

    locator_by_member = {member: index for index, member in enumerate(spine_members, start=1)}

    def resolve_target(href: str, base_member: str) -> tuple[int, str, str]:
        raw_path, separator, raw_anchor = href.partition("#")
        path = unquote(raw_path)
        member = _epub_archive_member(
            posixpath.join(posixpath.dirname(base_member), path),
            name_set,
            archive_prefix,
        )
        return (
            locator_by_member.get(member, 0),
            member,
            unquote(raw_anchor) if separator else "",
        )

    rows: list[EpubOutlineItem] = []
    if nav_member:
        nav_root = _epub_parse_member(zf, nav_member, filename)
        if nav_root is not None:
            nav_nodes = [node for node in nav_root.iter() if _local_name(node.tag) == "nav"]
            toc_nav = next(
                (
                    node
                    for node in nav_nodes
                    if "toc"
                    in str(
                        node.get("{http://www.idpf.org/2007/ops}type")
                        or node.get("epub:type")
                        or ""
                    ).split()
                ),
                nav_nodes[0] if nav_nodes else None,
            )

            def walk_nav(node: Any, level: int) -> None:
                for child in node:
                    name = _local_name(child.tag)
                    if name == "li":
                        link = next(
                            (item for item in child if _local_name(item.tag) in {"a", "span"}),
                            None,
                        )
                        href = str(link.get("href") or "") if link is not None else ""
                        title = _epub_element_text(link) if link is not None else ""
                        locator, source_href, source_anchor = (
                            resolve_target(href, nav_member) if href else (0, "", "")
                        )
                        if locator and title:
                            rows.append(
                                EpubOutlineItem(
                                    locator,
                                    title,
                                    max(1, level),
                                    source_href,
                                    source_anchor,
                                )
                            )
                        for item in child:
                            if _local_name(item.tag) == "ol":
                                walk_nav(item, level + 1)
                    elif name == "ol":
                        walk_nav(child, level)

            if toc_nav is not None:
                walk_nav(toc_nav, 1)

    if not rows and ncx_member:
        ncx_root = _epub_parse_member(zf, ncx_member, filename)
        if ncx_root is not None:

            def walk_ncx(node: Any, level: int) -> None:
                for point in node:
                    if _local_name(point.tag) != "navPoint":
                        continue
                    label = next(
                        (item for item in point.iter() if _local_name(item.tag) == "navLabel"),
                        None,
                    )
                    content = next(
                        (item for item in point if _local_name(item.tag) == "content"),
                        None,
                    )
                    title = _epub_element_text(label) if label is not None else ""
                    href = str(content.get("src") or "") if content is not None else ""
                    locator, source_href, source_anchor = (
                        resolve_target(href, ncx_member) if href else (0, "", "")
                    )
                    if locator and title:
                        rows.append(
                            EpubOutlineItem(
                                locator,
                                title,
                                max(1, level),
                                source_href,
                                source_anchor,
                            )
                        )
                    walk_ncx(point, level + 1)

            nav_map = next(
                (node for node in ncx_root.iter() if _local_name(node.tag) == "navMap"),
                None,
            )
            if nav_map is not None:
                walk_ncx(nav_map, 1)
    return rows


def extract_epub_spine(
    data: bytes,
    filename: str,
) -> tuple[tuple[EpubSpineUnit, ...], tuple[EpubOutlineItem, ...]]:
    """Return safe, source-addressed EPUB spine units and its nested outline."""
    _check_magic(".epub", data, filename)
    with _open_ooxml(data, filename) as zf:
        _validate_epub_archive(zf, filename)
        members = _epub_content_files(zf, filename)
        units: list[EpubSpineUnit] = []
        for member in members:
            text = _epub_chapter_text(zf, member, filename)
            heading = ""
            root = _epub_parse_member(zf, member, filename)
            if root is not None:
                heading_node = next(
                    (
                        node
                        for node in root.iter()
                        if _local_name(node.tag) in {"h1", "h2", "title"}
                        and _epub_element_text(node)
                    ),
                    None,
                )
                if heading_node is not None:
                    heading = _epub_element_text(heading_node)
            units.append(EpubSpineUnit(href=member, text=text, title=heading))
        outline = _epub_package_navigation(zf, filename, members)
    return tuple(units), tuple(outline)


def normalize_epub_archive(data: bytes, filename: str) -> bytes:
    """Return an EPUB archive that browser OCF readers can open directly.

    The text extractor understands Finder-style packages with a top-level
    directory and ``__MACOSX`` residue. Browser EPUB readers are stricter: they
    expect ``META-INF/container.xml`` at the archive root. Repack only those
    non-conforming archives so ordinary books keep their original bytes.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            _validate_epub_archive(zf, filename)
            infos = [info for info in zf.infolist() if not info.is_dir()]
            useful = [info for info in infos if not _epub_is_packaging_residue(info.filename)]
            has_residue = len(useful) != len(infos)
            container = next(
                (info.filename for info in useful if info.filename.endswith(_EPUB_CONTAINER_PATH)),
                "",
            )
            prefix = container[: -len(_EPUB_CONTAINER_PATH)] if container else ""
            if prefix and not all(info.filename.startswith(prefix) for info in useful):
                # A package document buried among unrelated root files is not
                # a wrapped book. Leave it for the extractor's fallback path.
                prefix = ""
            if not prefix and not has_residue:
                return data

            output = io.BytesIO()
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as normalized:
                mimetype_name = f"{prefix}mimetype"
                mimetype_info = next(
                    (info for info in useful if info.filename == mimetype_name), None
                )
                if mimetype_info is None:
                    normalized.writestr(
                        "mimetype",
                        b"application/epub+zip",
                        compress_type=zipfile.ZIP_STORED,
                    )
                else:
                    normalized.writestr(
                        "mimetype",
                        zf.read(mimetype_info),
                        compress_type=zipfile.ZIP_STORED,
                    )

                for info in useful:
                    name = info.filename[len(prefix) :] if prefix else info.filename
                    if not name or name == "mimetype":
                        continue
                    normalized.writestr(name, zf.read(info), compress_type=zipfile.ZIP_DEFLATED)
            return output.getvalue()
    except zipfile.BadZipFile as exc:
        raise CorruptDocumentError(
            f"{filename}: failed to open Office ZIP package ({exc})", filename=filename
        ) from exc
    except OSError as exc:
        raise CorruptDocumentError(
            f"{filename}: failed to normalize EPUB archive ({exc})", filename=filename
        ) from exc


def _extract_epub(data: bytes, filename: str) -> str:
    """Extract the reading text of an EPUB with only the standard library."""
    units, _ = extract_epub_spine(data, filename)
    return "\n\n".join(unit.text for unit in units if unit.text)


def _validate_epub_archive(zf: zipfile.ZipFile, filename: str) -> None:
    """Reject oversized or suspicious EPUB ZIPs before reading any member."""
    members = [info for info in zf.infolist() if not info.is_dir()]
    if len(members) > _EPUB_MAX_MEMBERS:
        raise DocumentTooLargeError(
            f"{filename}: EPUB has too many archive members ({len(members)})",
            filename=filename,
        )

    total = 0
    for info in members:
        if info.file_size > _EPUB_MAX_MEMBER_BYTES:
            raise DocumentTooLargeError(
                f"{filename}: EPUB member {info.filename} is too large",
                filename=filename,
            )
        total += info.file_size
        if total > _EPUB_MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise DocumentTooLargeError(
                f"{filename}: EPUB uncompressed contents are too large",
                filename=filename,
            )
        if info.compress_size and info.file_size / info.compress_size > _EPUB_MAX_COMPRESSION_RATIO:
            raise DocumentTooLargeError(
                f"{filename}: EPUB member {info.filename} has a suspicious compression ratio",
                filename=filename,
            )


def _open_ooxml(data: bytes, filename: str) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise CorruptDocumentError(
            f"{filename}: failed to open Office ZIP package ({exc})", filename=filename
        ) from exc


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _attribute_by_local_name(node: Any, local: str) -> str:
    """Read an attribute by its local name, ignoring the namespace URI.

    Transitional and Strict Open XML put the same ``r:id`` attribute in different
    namespaces (``.../officeDocument/2006/relationships`` vs
    ``http://purl.oclc.org/ooxml/officeDocument/relationships``), so matching the
    local name keeps both conformance modes working.
    """
    for key, value in node.attrib.items():
        if _local_name(key) == local and value:
            return value
    return ""


def _parse_xml_member(zf: zipfile.ZipFile, member: str, filename: str) -> Any | None:
    try:
        raw = zf.read(member)
    except KeyError:
        return None
    from defusedxml import ElementTree as DefusedElementTree
    from defusedxml.common import DefusedXmlException

    try:
        return DefusedElementTree.fromstring(raw)
    except (DefusedElementTree.ParseError, DefusedXmlException) as exc:
        raise CorruptDocumentError(
            f"{filename}: failed to parse {member} ({exc})", filename=filename
        ) from exc


def _collect_ooxml_text(node: Any) -> str:
    parts: list[str] = []
    for child in node.iter():
        name = _local_name(child.tag)
        if name == "t" and child.text:
            parts.append(child.text)
        elif name == "tab":
            parts.append("\t")
        elif name in {"br", "cr"}:
            parts.append("\n")
    return "".join(parts).strip()


def _extract_paragraph_text(
    root: Any, *, renderer: Callable[[Any], str] = _collect_ooxml_text
) -> list[str]:
    paragraphs: list[str] = []
    for node in root.iter():
        if _local_name(node.tag) != "p":
            continue
        text = renderer(node).strip()
        if text:
            paragraphs.append(text)
    if paragraphs:
        return paragraphs
    text = renderer(root).strip()
    return [text] if text else []


def _extract_docx_ooxml(
    data: bytes, filename: str, *, prepare_xml: Callable[[Any], None] | None = None
) -> str:
    with _open_ooxml(data, filename) as zf:
        names = zf.namelist()
        content_members = ["word/document.xml"]
        content_members.extend(
            sorted(
                name
                for name in names
                if re.match(r"word/(header|footer|footnotes|endnotes|comments)\d*\.xml$", name)
            )
        )

        chunks: list[str] = []
        for member in content_members:
            root = _parse_xml_member(zf, member, filename)
            if root is None:
                continue
            if prepare_xml is not None:
                prepare_xml(root)
            for paragraph in docx_paragraphs(root):
                text = render_docx_text(paragraph, nested_paragraphs=False).strip()
                if text:
                    chunks.append(text)
        return "\n\n".join(chunks)


def _xlsx_string_item_text(node: Any) -> str:
    """Text of a SpreadsheetML string item (``<si>`` or ``<is>``).

    Only the plain ``<t>`` and rich-text ``<r><t>`` runs are cell text.
    ``<rPh>`` runs hold phonetic readings (furigana) for East Asian text and
    are not part of the value, matching what openpyxl and Excel show.
    """
    parts: list[str] = []
    for child in node:
        name = _local_name(child.tag)
        if name == "t":
            parts.append(child.text or "")
        elif name == "r":
            parts.extend(sub.text or "" for sub in child if _local_name(sub.tag) == "t")
    return "".join(parts).strip()


def _xlsx_shared_strings(zf: zipfile.ZipFile, filename: str) -> list[str]:
    root = _parse_xml_member(zf, "xl/sharedStrings.xml", filename)
    if root is None:
        return []
    strings: list[str] = []
    for node in root:
        if _local_name(node.tag) != "si":
            continue
        strings.append(_xlsx_string_item_text(node))
    return strings


def _xlsx_sheet_names(zf: zipfile.ZipFile, filename: str) -> dict[str, str] | None:
    """Resolve worksheet parts and titles in workbook order, when available.

    ``None`` means the archive has no ``workbook.xml`` or declares no sheet at
    all, so the caller may fall back to scanning parts. An empty dict means the
    workbook does declare sheets but none of them could be located: scanning
    every ``sheet*.xml`` then would read parts the workbook never referenced
    (orphans left behind by a deleted sheet).
    """
    root = _parse_xml_member(zf, "xl/workbook.xml", filename)
    if root is None:
        return None
    rels = _parse_xml_member(zf, "xl/_rels/workbook.xml.rels", filename)
    targets: dict[str, str] = {}
    external_ids: set[str] = set()
    for node in rels if rels is not None else []:
        if _local_name(node.tag) != "Relationship":
            continue
        rid = node.get("Id")
        if node.get("TargetMode") == "External":
            # The part lives outside the package; a worksheet of that number in
            # this file is a different sheet and must not stand in for it.
            external_ids.add(rid)
            continue
        targets[rid] = node.get("Target", "")
    members = set(zf.namelist())
    out: dict[str, str] = {}
    declared = 0
    for node in root.iter():
        if _local_name(node.tag) != "sheet":
            continue
        declared += 1
        title = node.get("name") or f"sheet{declared}"
        rid = _attribute_by_local_name(node, "id")
        if rid in external_ids:
            continue
        target = targets.get(rid, "")
        if target:
            member = posixpath.normpath(
                target.lstrip("/") if target.startswith("/") else f"xl/{target}"
            )
            if member in members:
                out[member] = title
                continue
        # The relationship did not resolve (a Strict workbook before the local
        # name fix, or a missing/stale rels file). Excel writes worksheet parts
        # as ``sheetN.xml`` in workbook order, so the declaration ordinal is the
        # best remaining link — and it still names only declared sheets.
        ordinal = f"xl/worksheets/sheet{declared}.xml"
        if ordinal in members:
            out[ordinal] = title
    return out if declared else None


def _xlsx_cell_text(cell: Any, shared_strings: list[str]) -> str:
    cell_type = cell.attrib.get("t", "")
    if cell_type == "inlineStr":
        return "".join(
            _xlsx_string_item_text(child) for child in cell if _local_name(child.tag) == "is"
        )

    value = ""
    for child in cell:
        if _local_name(child.tag) == "v":
            value = child.text or ""
            break

    if cell_type == "b" and value in {"0", "1"}:
        return "True" if value == "1" else "False"
    if cell_type == "s":
        try:
            return shared_strings[int(value)]
        except (ValueError, IndexError):
            return value
    return value


def _extract_xlsx_ooxml(data: bytes, filename: str) -> str:
    with _open_ooxml(data, filename) as zf:
        shared_strings = _xlsx_shared_strings(zf, filename)
        sheet_names = _xlsx_sheet_names(zf, filename)
        if sheet_names is None:
            # Best-effort extraction for archives with no workbook metadata at
            # all. A workbook that does declare sheets keeps its own list, so
            # parts it never referenced are not read.
            sheet_members = sorted(
                (name for name in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", name)),
                key=lambda name: [
                    int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)
                ],
            )
            sheet_names = {member: f"sheet{index}" for index, member in enumerate(sheet_members, 1)}

        sheets: list[str] = []
        for member, sheet_name in sheet_names.items():
            root = _parse_xml_member(zf, member, filename)
            if root is None:
                continue
            rows: list[str] = []
            for row in root.iter():
                if _local_name(row.tag) != "row":
                    continue
                cells: list[str] = []
                for cell in row:
                    if _local_name(cell.tag) != "c":
                        continue
                    reference = re.fullmatch(r"([A-Za-z]{1,3})[1-9]\d*", cell.get("r", ""))
                    column = 0
                    if reference:
                        for letter in reference.group(1).upper():
                            column = column * 26 + ord(letter) - ord("A") + 1
                    text = _xlsx_cell_text(cell, shared_strings)
                    # XFD is the final Excel column. Invalid/missing references
                    # keep the legacy sequential fallback without huge padding.
                    if 1 <= column <= 16384:
                        cells.extend([""] * max(0, column - len(cells)))
                        cells[column - 1] = text
                    else:
                        cells.append(text)
                row_text = "\t".join(cells)
                if row_text.strip():
                    rows.append(row_text)
            if rows:
                sheets.append(f"--- Sheet: {sheet_name} ---\n" + "\n".join(rows))
        return "\n\n".join(sheets)


def _pptx_ooxml_lines(node: Any) -> Iterable[str]:
    """Preserve slide paragraphs and the column position of table cells."""
    name = _local_name(node.tag)
    if name == "tbl":
        for row in node:
            if _local_name(row.tag) == "tr":
                cells = [
                    "\n".join(_extract_paragraph_text(cell)).strip()
                    for cell in row
                    if _local_name(cell.tag) == "tc"
                ]
                if any(cells):
                    yield "\t".join(cells).rstrip("\t")
    elif name == "p":
        text = _collect_ooxml_text(node)
        if text:
            yield text
    else:
        for child in node:
            yield from _pptx_ooxml_lines(child)


def _extract_pptx_ooxml(data: bytes, filename: str) -> tuple[str, ...]:
    with _open_ooxml(data, filename) as zf:
        slide_members = ordered_pptx_slide_members(zf)
        slides: list[str] = []
        for member in slide_members:
            root = _parse_xml_member(zf, member, filename)
            paragraphs = (
                list(_pptx_ooxml_lines(root)) or _extract_paragraph_text(root)
                if root is not None
                else []
            )
            slides.append("\n".join(paragraphs))
        return tuple(slides)


def _collect_pptx_shape_text(shape, out: list[str]) -> None:
    """Recurse into groups + tables, same semantics as nanobot's version."""
    sub_shapes = getattr(shape, "shapes", None)
    if sub_shapes is not None:
        for sub in sub_shapes:
            _collect_pptx_shape_text(sub, out)
        return

    if getattr(shape, "has_table", False):
        for row in shape.table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            # Keep empty cells so each value stays under its column header;
            # empty cells at the end of a row shift nothing, so they go.
            if any(cells):
                out.append("\t".join(cells).rstrip("\t"))
        return

    text = getattr(shape, "text", "")
    if text:
        out.append(text)


def _embedded_images_for_document(filename: str, data: bytes) -> tuple[EmbeddedImage, ...]:
    """Best-effort embedded-image harvest for the chat attachment path.

    Re-parses the document after the text pass (the shared text API stays
    text-only for its many callers). Failures never fail the message — the
    text extraction result stands on its own.
    """
    ext = _ext(filename)
    try:
        if ext == ".docx":
            return extract_docx_rich(data).collection.images
        if ext == ".pptx":
            return extract_pptx_rich(data).collection.images
        if ext == ".pdf":
            return extract_pdf_images(data).collection.images
    except Exception:
        logger.info("embedded image extraction failed for %s", filename, exc_info=True)
    return ()


async def extract_chat_documents(records: list[dict]) -> tuple[list[str], list[dict]]:
    """Keep native PDF text and image extraction off the API event loop."""
    if not any(
        _ext(str(record.get("filename") or "")) == ".pdf" and record.get("base64")
        for record in records
    ):
        return extract_documents_from_records(records, retain_native_pdf_markdown=True)

    from deeptutor.runtime.isolated_worker import run_in_isolated_process

    # Keep the full batch together so quotas and embedded image ordering match
    # the in-process extraction. Resolve the policy in the caller's workspace.
    # Image-heavy PDFs can take several minutes even with attachment size caps.
    return await run_in_isolated_process(
        "deeptutor.utils.document_extractor:extract_documents_from_records",
        records,
        timeout=600.0,
        kwargs={"limits": _current_limits(), "retain_native_pdf_markdown": True},
    )


def extract_documents_from_records(
    records: Iterable[dict],
    *,
    limits: tuple[int, int, int, int] | None = None,
    retain_native_pdf_markdown: bool = False,
) -> tuple[list[str], list[dict]]:
    """Process a list of attachment records from the WS payload.

    Parameters
    ----------
    records:
        Raw attachment records as parsed by the turn runtime
        (``{"type", "url", "base64", "filename", "mime_type"}``).
    limits:
        Optional caller-resolved per-file and total byte and text quotas,
        in the same order as ``_current_limits()``.
    retain_native_pdf_markdown:
        Include the complete native Markdown and source digest for the chat
        parser and reserve the positions of PDFs it will read from storage.

    Returns
    -------
    (doc_texts, updated_records)
        ``doc_texts`` is a list of strings formatted as
        ``"[File: <name>]\\n<text>"`` (one per processed or skipped doc).
        ``updated_records`` is the input list with the ``base64`` field
        cleared on successfully-extracted docs (to save DB space), an
        ``extracted_chars`` field added, and the extracted plain text
        stored under ``extracted_text`` so the chat UI can preview office
        documents without re-running the parser. Image / non-document
        records are returned unchanged.

        Documents with embedded pictures additionally emit image-type
        records (one per extracted picture, base64-filled, ``embedded``
        flag set) immediately after the document's own record; callers
        persist them so the multimodal pipeline forwards the pictures to
        vision-capable models and the UI previews them inline.
    """
    doc_texts: list[str] = []
    updated: list[dict] = []
    max_file_bytes, max_total_bytes, max_chars_per_doc, max_chars_total = (
        limits if limits is not None else _current_limits()
    )
    total_bytes = 0
    total_chars = 0
    over_quota = False
    embedded_images = 0
    embedded_image_bytes = 0

    for raw in records:
        record = dict(raw)
        replay_text = record.pop("_replay_text", None)
        replay_limits = record.pop("_replay_limits", None)
        filename = str(record.get("filename") or "")
        is_archive = _ext(filename) == ".zip"
        if not is_archive and not is_document_extension(filename):
            updated.append(record)
            continue

        b64 = record.get("base64") or ""
        if not b64:
            # The chat parser fills this block from storage. Without a slot
            # it would append the PDF after all newly uploaded documents.
            if retain_native_pdf_markdown and record.get("url") and _ext(filename) == ".pdf":
                doc_texts.append(f"[File: {filename}]\n")
            elif replay_text:
                # Reuse the saved extraction without parsing Office bytes again
                # or duplicating embedded images. Limits can change between turns.
                remaining = max_chars_total - total_chars
                if remaining <= 0:
                    doc_texts.append(
                        f"[File: {filename} — skipped: total extracted-text quota exceeded]"
                    )
                else:
                    text = _limit_replayed_text(
                        replay_text,
                        replay_limits,
                        max_chars_per_doc,
                        remaining,
                        is_archive=is_archive,
                    )
                    record["extracted_text"] = text
                    record["extracted_chars"] = len(text)
                    total_chars += len(text)
                    doc_texts.append(f"[File: {filename}]\n{text}")
            updated.append(record)
            continue

        if over_quota:
            doc_texts.append(f"[File: {filename} — skipped: total attachment quota exceeded]")
            record["base64"] = ""
            record["extracted_chars"] = 0
            updated.append(record)
            continue

        try:
            data = base64.b64decode(b64, validate=False)
        except Exception as exc:
            doc_texts.append(f"[File: {filename} — could not be read: invalid base64 ({exc})]")
            record["base64"] = ""
            record["extracted_chars"] = 0
            updated.append(record)
            continue

        if total_bytes + len(data) > max_total_bytes:
            over_quota = True
            doc_texts.append(f"[File: {filename} — skipped: total attachment quota exceeded]")
            record["base64"] = ""
            record["extracted_chars"] = 0
            updated.append(record)
            continue

        total_bytes += len(data)
        retain_markdown = retain_native_pdf_markdown and _ext(filename) == ".pdf"

        try:
            if is_archive:
                text, images = _extract_zip(
                    filename, data, max_bytes=max_file_bytes, max_chars=max_chars_per_doc
                )
            else:
                text, images = _extract_document(
                    filename,
                    data,
                    max_bytes=max_file_bytes,
                    max_chars=None,
                )
        except DocumentExtractionError as exc:
            logger.info("Document extraction failed for %s: %s", filename, exc)
            doc_texts.append(f"[File: {filename} — could not be read: {exc}]")
            record["base64"] = ""
            record["extracted_chars"] = 0
            updated.append(record)
            continue

        remaining_budget = max_chars_total - total_chars
        if remaining_budget <= 0:
            doc_texts.append(f"[File: {filename} — skipped: total extracted-text quota exceeded]")
            record["base64"] = ""
            record["extracted_chars"] = 0
            updated.append(record)
            continue

        if retain_markdown and len(text) <= max_chars_per_doc:
            record["_native_pdf_markdown"] = (sha256(data).hexdigest(), text)

        original = len(text)
        text = _limit_document(text, original, max_chars_per_doc, remaining_budget)
        if _ext(filename) != ".pdf":
            record["extraction_limits"] = {
                "original": original,
                "per_doc": max_chars_per_doc,
                "remaining": remaining_budget,
                "image_offset": len(text),
            }

        # Harvest embedded pictures and emit them as image-type records right
        # after the document, so vision models see what the text refers to and
        # the UI previews them like any pasted screenshot.
        doc_id = str(record.get("id") or "")
        stem = filename[: -len(_ext(filename))] or filename
        # The PDF text pass already harvested the pictures for its page markers.
        if images is None:
            images = _embedded_images_for_document(filename, data)
        emitted: list[EmbeddedImage] = []
        for image in images:
            if embedded_images >= MAX_EMBEDDED_IMAGES_PER_TURN:
                break
            if embedded_image_bytes + len(image.data) > MAX_EMBEDDED_IMAGE_BYTES_PER_TURN:
                break
            ext = f".{image.name.rsplit('.', 1)[-1]}" if "." in image.name else ".png"
            embedded_images += 1
            embedded_image_bytes += len(image.data)
            emitted.append(image)
            updated.append(
                {
                    "type": "image",
                    "url": "",
                    "base64": base64.b64encode(image.data).decode("ascii"),
                    "filename": f"{stem}-image-{image_index_from_name(image.name):02d}{ext}",
                    "mime_type": image.mime_type,
                    "id": f"{doc_id}-e{image_index_from_name(image.name):02d}" if doc_id else "",
                    "embedded": True,
                }
            )
        if images and len(emitted) < len(images):
            text += (
                f"\n[{len(images) - len(emitted)} more embedded images in this file"
                " not attached (count/size limit)]"
            )
        if emitted:
            text += (
                f"\n[{len(emitted)} embedded images from this file are attached to this"
                " message; their numbers match the [图片 N] markers in this text]"
            )

        total_chars += len(text)
        doc_texts.append(f"[File: {filename}]\n{text}")
        record["base64"] = ""
        record["extracted_chars"] = len(text)
        record["extracted_text"] = text
        updated.append(record)

    return doc_texts, updated
