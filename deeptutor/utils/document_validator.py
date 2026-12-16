#!/usr/bin/env python
"""
Document Validator - Validation utilities for document uploads
"""

import mimetypes
import os
import re
from typing import ClassVar
import unicodedata

from deeptutor.utils.filenames import fit_filename_bytes

# Characters never kept in a folder segment of a user-supplied relative path.
_BAD_PATH_CHARS = re.compile(r'[\\:*?"<>|\x00-\x1f]')


class DocumentValidator:
    """Document validation utilities"""

    # Maximum file size in bytes (200MB), applied uniformly to every format.
    MAX_FILE_SIZE: ClassVar[int] = 200 * 1024 * 1024

    # Default consumers use the built-in text extractor. Engine-aware callers
    # pass an explicit policy; legacy Office requires a capable parser (#2338).
    ALLOWED_EXTENSIONS: ClassVar[set[str]] = {
        ".pdf",
        ".txt",
        ".md",
        ".docx",
        ".html",
        ".htm",
        ".xml",
        ".json",
        ".csv",
        ".xlsx",
        ".pptx",
        ".epub",
    }

    # MIME type mapping for additional validation
    ALLOWED_MIME_TYPES: ClassVar[set[str]] = {
        "application/pdf",
        "text/plain",
        "text/markdown",
        "application/msword",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/rtf",
        "text/html",
        "application/xml",
        "text/xml",
        "application/json",
        "text/csv",
        "application/vnd.ms-excel",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-powerpoint",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/epub+zip",
        "application/epub",
    }

    @staticmethod
    def _matching_extension(filename: str, allowed_extensions: set[str]) -> str:
        """Return the longest allowed suffix (for example ``.tar.gz``)."""
        lower_name = filename.lower()
        matches = [
            str(extension).lower()
            for extension in allowed_extensions
            if lower_name.endswith(str(extension).lower())
        ]
        return max(matches, key=len) if matches else ""

    @staticmethod
    def validate_upload_safety(
        filename: str, file_size: int | None, allowed_extensions: set[str] | None = None
    ) -> str:
        """
        Validate file upload safety

        Args:
            filename: Name of the file
            file_size: Size of the file in bytes, or None to skip size validation
            allowed_extensions: Optional override for allowed extensions

        Returns:
            Sanitized filename safe for filesystem use

        Raises:
            ValueError: If validation fails
        """
        # Check file size (skip if size is None)
        if file_size is not None and file_size > DocumentValidator.MAX_FILE_SIZE:
            raise ValueError(
                f"File too large: {file_size} bytes. Maximum allowed: {DocumentValidator.MAX_FILE_SIZE} bytes"
            )

        # Sanitize filename - remove path components and dangerous characters
        # Normalize Unicode and strip both POSIX and Windows path components.
        normalized_filename = unicodedata.normalize("NFC", filename)
        safe_name = normalized_filename.replace("\\", "/").rsplit("/", 1)[-1]
        # Remove null bytes and other control characters
        safe_name = re.sub(r"[\x00-\x1f\x7f]", "", safe_name)
        # Replace problematic characters
        safe_name = re.sub(r'[<>:"/\\|?*]', "_", safe_name)
        # ``None`` means the legacy built-in allow-list. An explicitly empty
        # set means the selected parser performs content-based detection (for
        # example remote Tika with custom parsers), so any suffix is accepted
        # while filename and size checks still apply.
        allow_any_extension = allowed_extensions is not None and not allowed_extensions
        extension_source = (
            DocumentValidator.ALLOWED_EXTENSIONS
            if allowed_extensions is None
            else allowed_extensions
        )
        exts_to_check = {str(extension).lower() for extension in extension_source}
        ext = DocumentValidator._matching_extension(safe_name, exts_to_check)
        if ext:
            safe_name = f"{safe_name[: -len(ext)]}{ext}"
        else:
            stem, fallback_ext = os.path.splitext(safe_name)
            ext = fallback_ext.lower()
            safe_name = f"{stem}{ext}"

        if (
            not safe_name
            or safe_name in (".", "..")
            or safe_name.strip("_") == ""
            or (allow_any_extension and safe_name.startswith("."))
        ):
            raise ValueError("Invalid filename")

        # Check file extension
        if not allow_any_extension and ext not in exts_to_check:
            raise ValueError(
                f"Unsupported file type: {ext}. Allowed types: {', '.join(exts_to_check)}"
            )

        # Additional MIME type validation for the legacy/default policy. For
        # caller-provided extension policies (for example the KB router's
        # FileTypeRouter list), the extension set is already the source of
        # truth; mimetypes is extension-derived and incomplete for many code
        # and config formats.
        guessed_mime, _ = mimetypes.guess_type(safe_name.lower())
        if (
            allowed_extensions is None
            and guessed_mime
            and guessed_mime not in DocumentValidator.ALLOWED_MIME_TYPES
        ):
            raise ValueError(
                f"MIME type validation failed: {guessed_mime}. File may be malicious or corrupted."
            )

        # Keep the name writable: a single path component is limited to 255
        # UTF-8 bytes on ext4, so trim the stem instead of failing at open().
        return fit_filename_bytes(safe_name, suffix=ext)

    @staticmethod
    def sanitize_relative_dir(rel_path: str | None, *, normalize: bool = True) -> str:
        """Return a safe POSIX relative folder path (folders only, no traversal).

        Used for every user-supplied folder layout — a browser folder pick and
        the members of an uploaded archive — so both land under ``raw/`` the
        same way. ``\\`` separators are accepted, empty and ``.`` segments
        are dropped (so an absolute path is re-rooted), unsafe characters are
        removed and each segment is capped at 128 characters. Segments are
        NFC-normalised by default like file names. Existing-path lookups may
        preserve the caller's spelling by passing ``normalize=False``.

        Raises:
            ValueError: If any segment is ``..``.
        """
        if not rel_path:
            return ""
        parts: list[str] = []
        normalized = unicodedata.normalize("NFC", str(rel_path)) if normalize else str(rel_path)
        for raw_seg in normalized.replace("\\", "/").split("/"):
            seg = raw_seg.strip()
            if seg in ("", "."):
                continue
            if seg == "..":
                raise ValueError("Invalid folder path")
            safe = fit_filename_bytes(_BAD_PATH_CHARS.sub("", seg).strip().strip(".")[:128])
            if safe:
                parts.append(safe)
        return "/".join(parts)

    @staticmethod
    def get_file_info(filename: str, file_size: int) -> dict:
        """
        Get file information

        Args:
            filename: Name of the file
            file_size: Size of the file in bytes

        Returns:
            Dictionary with file information
        """
        ext = (
            DocumentValidator._matching_extension(filename, DocumentValidator.ALLOWED_EXTENSIONS)
            or os.path.splitext(filename.lower())[1]
        )
        return {
            "filename": filename,
            "extension": ext,
            "size_bytes": file_size,
            "size_mb": round(file_size / (1024 * 1024), 2),
            "is_allowed": ext in DocumentValidator.ALLOWED_EXTENSIONS,
        }

    @staticmethod
    def validate_file(path: str) -> dict:
        """
        Validate that a file exists, is readable, and has valid content.

        Args:
            path: Path to the file to validate

        Returns:
            File info dictionary

        Raises:
            ValueError: If file is missing or validation fails
        """
        if not os.path.exists(path):
            raise ValueError(f"File not found: {path}")

        if not os.path.isfile(path):
            raise ValueError(f"Not a file: {path}")

        if not os.access(path, os.R_OK):
            raise ValueError(f"File not readable: {path}")

        size = os.path.getsize(path)
        filename = os.path.basename(path)

        # Validate using validate_upload_safety
        safe_name = DocumentValidator.validate_upload_safety(filename, size)

        return DocumentValidator.get_file_info(safe_name, size)
