"""
File Type Router
================

Centralized file type classification and routing for the RAG pipeline.
Determines the appropriate processing method for each document type.
"""

import codecs
from dataclasses import dataclass
from enum import Enum
import logging
from pathlib import Path
from typing import List

logger = logging.getLogger(__name__)


class DocumentType(Enum):
    """Document type classification."""

    PDF = "pdf"
    TEXT = "text"
    MARKDOWN = "markdown"
    DOCX = "docx"
    SPREADSHEET = "spreadsheet"
    PRESENTATION = "presentation"
    EPUB = "epub"
    IMAGE = "image"
    DOCUMENT = "document"
    UNKNOWN = "unknown"


@dataclass
class FileClassification:
    """Result of file classification."""

    parser_files: List[str]
    text_files: List[str]
    image_files: List[str]
    unsupported: List[str]


class FileTypeRouter:
    """File type router for the RAG pipeline.

    Classifies files before processing to route them to appropriate handlers:
    - PDF / Office / EPUB files -> parser-based text extraction
    - Text files -> Direct read (fast, simple)
    - Unsupported -> Skip with warning
    """

    PDF_EXTENSIONS = {".pdf"}
    OFFICE_EXTENSIONS = {".docx", ".xlsx", ".pptx"}
    EPUB_EXTENSIONS = {".epub"}
    PARSER_EXTENSIONS = PDF_EXTENSIONS | OFFICE_EXTENSIONS | EPUB_EXTENSIONS

    TEXT_EXTENSIONS = {
        # Plain text & docs
        ".txt",
        ".text",
        ".log",
        ".md",
        ".markdown",
        ".mdx",
        ".rst",
        ".asciidoc",
        # Data / config
        ".json",
        ".jsonc",
        ".json5",
        ".yaml",
        ".yml",
        ".toml",
        ".csv",
        ".tsv",
        ".ini",
        ".cfg",
        ".conf",
        ".env",
        ".properties",
        # Typesetting
        ".tex",
        ".latex",
        ".bib",
        # JavaScript / TypeScript family
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".mts",
        ".cts",
        ".jsx",
        ".tsx",
        # Web frameworks
        ".vue",
        ".svelte",
        # Python
        ".py",
        ".ipynb",
        # JVM languages
        ".java",
        ".kt",
        ".kts",
        ".scala",
        ".groovy",
        ".gradle",
        # Systems languages
        ".c",
        ".h",
        ".cpp",
        ".cc",
        ".cxx",
        ".hpp",
        ".hh",
        ".hxx",
        ".cs",
        ".go",
        ".rs",
        ".zig",
        ".nim",
        # Apple platforms
        ".swift",
        ".m",
        ".mm",
        # Scripting
        ".rb",
        ".php",
        ".pl",
        ".pm",
        ".lua",
        ".r",
        ".jl",
        ".dart",
        # Functional
        ".hs",
        ".clj",
        ".cljs",
        ".cljc",
        ".ex",
        ".exs",
        ".erl",
        ".ml",
        ".mli",
        ".fs",
        ".fsx",
        ".lisp",
        ".lsp",
        ".scm",
        ".rkt",
        # Web markup / styles
        ".html",
        ".htm",
        ".xml",
        ".svg",
        ".css",
        ".scss",
        ".sass",
        ".less",
        # Smart contracts
        ".sol",
        # Shells / editors
        ".sh",
        ".bash",
        ".zsh",
        ".fish",
        ".ps1",
        ".vim",
        # Query / IDL
        ".sql",
        ".graphql",
        ".gql",
        ".proto",
        # Build / infra
        ".cmake",
        ".mk",
        ".tf",
        ".hcl",
        ".nginxconf",
        ".dockerfile",
    }

    IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".tif"}

    @classmethod
    def get_document_type(cls, file_path: str) -> DocumentType:
        """Classify a single file by its type."""
        ext = cls.get_extension(file_path)

        if ext in cls.PDF_EXTENSIONS:
            return DocumentType.PDF
        elif ext in cls.TEXT_EXTENSIONS:
            return DocumentType.TEXT
        elif ext == ".docx":
            return DocumentType.DOCX
        elif ext == ".xlsx":
            return DocumentType.SPREADSHEET
        elif ext == ".pptx":
            return DocumentType.PRESENTATION
        elif ext in cls.EPUB_EXTENSIONS:
            return DocumentType.EPUB
        elif ext in cls.IMAGE_EXTENSIONS:
            return DocumentType.IMAGE
        elif ext in cls.get_parser_extensions():
            # Formats added by optional rich parsers, such as OpenDocument,
            # legacy Office, mail, archives, audio/video and scientific data.
            return DocumentType.DOCUMENT
        else:
            if cls._is_text_file(file_path):
                return DocumentType.TEXT
            if cls.active_parser_accepts_any_format():
                return DocumentType.DOCUMENT
            return DocumentType.UNKNOWN

    @classmethod
    def _is_text_file(cls, file_path: str, sample_size: int = 8192) -> bool:
        """Detect if a file is text-based by examining its content."""
        try:
            with open(file_path, "rb") as f:
                chunk = f.read(sample_size)
                if b"\x00" in chunk:
                    return False
                decoder = codecs.getincrementaldecoder("utf-8")()
                decoder.decode(chunk, final=False)
                # Finish only a code point cut by the sample, never ignore bad bytes.
                while decoder.getstate()[0]:
                    extra = f.read(1)
                    decoder.decode(extra, final=not extra)
            return True
        except (UnicodeDecodeError, IOError, OSError):
            return False

    @classmethod
    def classify_files(cls, file_paths: List[str]) -> FileClassification:
        """Classify a list of files by processing method."""
        parser_files = []
        text_files = []
        image_files = []
        unsupported = []

        for path in file_paths:
            doc_type = cls.get_document_type(path)

            if doc_type in (
                DocumentType.PDF,
                DocumentType.DOCX,
                DocumentType.SPREADSHEET,
                DocumentType.PRESENTATION,
                DocumentType.EPUB,
                DocumentType.DOCUMENT,
            ):
                parser_files.append(path)
            elif doc_type in (DocumentType.TEXT, DocumentType.MARKDOWN):
                text_files.append(path)
            elif doc_type == DocumentType.IMAGE:
                image_files.append(path)
            else:
                unsupported.append(path)

        logger.debug(
            f"Classified {len(file_paths)} files: "
            f"{len(parser_files)} parser, {len(text_files)} text, "
            f"{len(image_files)} image, {len(unsupported)} unsupported"
        )

        return FileClassification(
            parser_files=parser_files,
            text_files=text_files,
            image_files=image_files,
            unsupported=unsupported,
        )

    TEXT_DECODING_CANDIDATES = (
        "utf-8",
        "utf-8-sig",
        "gbk",
        "gb2312",
        "gb18030",
        "cp1252",
        "latin-1",
    )

    @classmethod
    def decode_bytes(
        cls, data: bytes, *, encoding: str | None = None, language_hint: str | None = None
    ) -> str:
        """Decode uploaded text, using an explicit encoding or the user's locale.

        Short cp1254 strings can be valid GBK (#2132, #2133); bytes alone cannot
        disambiguate them. UTF-8 always wins by default. Turkish UI users then
        prefer their Windows ANSI encoding; other users retain Chinese fallback
        order. An explicit encoding is strict and never silently substituted.
        """
        if encoding is not None:
            return data.decode(encoding)
        # Prefer a byte-order mark when the caller did not select an encoding.
        for marks, codec in (
            ((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE), "utf-32"),
            ((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE), "utf-16"),
            ((codecs.BOM_UTF8,), "utf-8-sig"),
        ):
            if data.startswith(marks):
                return data.decode(codec, errors="replace")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            pass
        if language_hint is None:
            from deeptutor.services.settings.interface_settings import get_ui_language

            language_hint = get_ui_language()
        candidates: tuple[str, ...] = cls.TEXT_DECODING_CANDIDATES[2:]
        if language_hint.lower().replace("_", "-").split("-")[0] == "tr":
            candidates = ("cp1254", *candidates)
        for candidate in candidates:
            try:
                return data.decode(candidate)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="replace")

    @classmethod
    async def read_text_file(
        cls, file_path: str, *, encoding: str | None = None, language_hint: str | None = None
    ) -> str:
        """Read text with the same decoding policy as in-memory uploads."""
        text = (
            cls.decode_bytes(
                Path(file_path).read_bytes(), encoding=encoding, language_hint=language_hint
            )
            .replace("\r\n", "\n")
            .replace("\r", "\n")
        )

        suffix = Path(file_path).suffix.lower()
        if suffix == ".bib":
            from deeptutor.utils.bibtex_converter import bibtex_to_markdown

            return bibtex_to_markdown(text, Path(file_path).stem)
        if suffix == ".ipynb":
            from deeptutor.utils.ipynb_converter import ipynb_to_markdown

            return ipynb_to_markdown(text, Path(file_path).stem)
        return text

    @classmethod
    def needs_parser(cls, file_path: str) -> bool:
        """Quick check if a single file needs parser processing."""
        doc_type = cls.get_document_type(file_path)
        return doc_type in (
            DocumentType.PDF,
            DocumentType.DOCX,
            DocumentType.SPREADSHEET,
            DocumentType.PRESENTATION,
            DocumentType.EPUB,
            DocumentType.IMAGE,
            DocumentType.DOCUMENT,
        )

    @classmethod
    def is_text_readable(cls, file_path: str) -> bool:
        """Check if a file can be read directly as text."""
        doc_type = cls.get_document_type(file_path)
        return doc_type in (DocumentType.TEXT, DocumentType.MARKDOWN)

    @classmethod
    def get_supported_extensions(cls) -> set[str]:
        """Get the set of all supported file extensions."""
        return cls.get_parser_extensions() | cls.TEXT_EXTENSIONS | cls.IMAGE_EXTENSIONS

    @classmethod
    def get_parser_extensions(cls) -> set[str]:
        """Parser-backed formats accepted by the knowledge-base pipeline.

        The built-in set remains separate because ``document_extractor`` uses
        it for text-only parsing. Lightweight format helpers contribute every
        adapter's current upstream list without importing optional engines.
        """
        from deeptutor.services.parsing.engines.formats import known_parser_formats

        return cls.PARSER_EXTENSIONS | set(known_parser_formats())

    @classmethod
    def accepted_upload_extensions(cls) -> set[str]:
        from deeptutor.services.parsing.service import get_parse_service

        return get_parse_service().accepted_extensions()

    @classmethod
    def upload_extensions_for_engine(cls, engine: str) -> set[str]:
        """Formats a knowledge base pinned to ``engine`` can index.

        A pinned engine has no fallback parser, but text files are read directly
        whatever the engine. An engine that detects formats itself is limited to
        the known ones, which are all that indexing collects from disk.
        """
        from deeptutor.services.parsing.engines.factory import get_parser

        formats = {extension.lower() for extension in get_parser(engine).supported_formats()}
        return formats | cls.TEXT_EXTENSIONS if formats else cls.get_supported_extensions()

    @classmethod
    def active_parser_accepts_any_format(cls) -> bool:
        """Whether the selected engine delegates format detection at runtime."""
        try:
            from deeptutor.services.parsing.engines.factory import get_parser
            from deeptutor.services.parsing.service import get_parse_service

            service = get_parse_service()
            return not get_parser(service.active_engine()).supported_formats()
        except Exception:
            return False

    @classmethod
    def get_extension(
        cls, file_path: str | Path, extensions: set[str] | frozenset[str] | None = None
    ) -> str:
        """Return the longest recognized suffix, including compound suffixes."""
        name = Path(file_path).name.lower()
        candidates = extensions if extensions is not None else cls.get_supported_extensions()
        matches = [
            extension.lower() for extension in candidates if name.endswith(extension.lower())
        ]
        return max(matches, key=len) if matches else Path(file_path).suffix.lower()

    @classmethod
    def has_supported_extension(cls, file_path: str | Path) -> bool:
        """Return True when ``file_path`` has a supported extension.

        The check is case-insensitive so files such as ``Report.PDF`` are
        discovered consistently across upload, CLI, folder sync, and reindex.
        """
        if cls.active_parser_accepts_any_format():
            return True
        supported = cls.get_supported_extensions()
        return cls.get_extension(file_path, supported) in supported

    @classmethod
    def collect_supported_files(cls, directory: str | Path, recursive: bool = False) -> list[Path]:
        """Collect supported files from a directory with case-insensitive suffix matching."""
        root = Path(directory)
        if not root.exists() or not root.is_dir():
            return []

        paths = root.rglob("*") if recursive else root.iterdir()
        return sorted(
            (path for path in paths if path.is_file() and cls.has_supported_extension(path)),
            key=lambda path: str(path).lower(),
        )

    @classmethod
    def get_glob_patterns(cls) -> list[str]:
        """Get glob patterns for file searching."""
        return [f"*{ext}" for ext in sorted(cls.get_supported_extensions())]
