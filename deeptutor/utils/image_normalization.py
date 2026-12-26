"""Normalize HEIC/HEIF image attachments to upright JPEG for vision input."""

from __future__ import annotations

import base64
import io
from pathlib import PurePosixPath
import threading
from typing import Any

_HEIF_MIME_TYPES = frozenset(
    {"image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"}
)
_HEIF_EXTENSIONS = frozenset({".heic", ".heif", ".hif"})
_HEIC_BRANDS = frozenset({b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs"})
_HEIF_CONTAINER_BRANDS = frozenset({b"mif1", b"msf1"})
_AVIF_BRANDS = frozenset({b"avif", b"avis"})

_JPEG_QUALITY = 90
_OPENER_LOCK = threading.Lock()
_OPENER_REGISTERED = False


class ImageAttachmentError(ValueError):
    """Actionable failure decoding or converting an attached image."""

    error_code = "invalid_attachment"
    retryable = False

    def __init__(self, message: str, *, filename: str = "") -> None:
        super().__init__(message)
        self.filename = filename


def _strip_data_url(raw_base64: str) -> tuple[str, str]:
    value = (raw_base64 or "").strip()
    if value.startswith("data:") and "," in value:
        header, payload = value.split(",", 1)
        mime = header[len("data:") :].split(";", 1)[0].strip().lower()
        return payload.strip(), mime
    return value, ""


def is_heif_bytes(data: bytes) -> bool:
    """Return True when *data* starts with an ISO BMFF HEIC/HEIF ``ftyp`` box."""
    if len(data) < 12 or data[4:8] != b"ftyp":
        return False
    major = data[8:12]
    if major in _AVIF_BRANDS:
        return False
    if major in _HEIC_BRANDS:
        return True
    box_size = int.from_bytes(data[0:4], "big")
    end = min(len(data), box_size if box_size >= 16 else len(data), 256)
    compat = {data[i : i + 4] for i in range(16, end - 3, 4)}
    if compat & _HEIC_BRANDS:
        return True
    return major in _HEIF_CONTAINER_BRANDS and not bool(compat & _AVIF_BRANDS)


def _declared_heif(filename: str, mime_type: str) -> bool:
    mime = (mime_type or "").split(";", 1)[0].strip().lower()
    ext = PurePosixPath((filename or "").strip()).suffix.lower()
    return mime in _HEIF_MIME_TYPES or ext in _HEIF_EXTENSIONS


def is_heif_attachment(record: dict[str, Any]) -> bool:
    """Quick pre-check so non-HEIC records avoid ``asyncio.to_thread``."""
    if str(record.get("type") or "").strip().lower() in {"quote", "answer"}:
        return False
    filename = str(record.get("filename") or "")
    payload, data_mime = _strip_data_url(str(record.get("base64") or ""))
    mime_type = str(record.get("mime_type") or "") or data_mime
    if _declared_heif(filename, mime_type):
        return True
    normalized_mime = mime_type.split(";", 1)[0].strip().lower()
    if normalized_mime.startswith("text/"):
        return False
    prefix = payload[:352]
    trimmed = prefix[: len(prefix) - (len(prefix) % 4)]
    if not trimmed:
        return False
    try:
        return is_heif_bytes(base64.b64decode(trimmed, validate=False))
    except Exception:
        return False


def _jpeg_filename(filename: str) -> str:
    cleaned = (filename or "").strip()
    if not cleaned:
        return "image.jpg"
    suffix = PurePosixPath(cleaned).suffix
    return f"{cleaned[: -len(suffix)]}.jpg" if suffix else f"{cleaned}.jpg"


def _ensure_heif_opener(label: str, filename: str) -> tuple[Any, Any]:
    global _OPENER_REGISTERED
    try:
        from PIL import Image, ImageOps
        import pillow_heif
    except ImportError as exc:
        raise ImageAttachmentError(
            f"Could not decode HEIC/HEIF photo '{label}' because HEIF support "
            "(Pillow + pillow-heif) is not installed. Install 'pillow-heif' or "
            "convert the photo to JPEG or PNG and attach it again.",
            filename=filename,
        ) from exc

    if not _OPENER_REGISTERED:
        with _OPENER_LOCK:
            if not _OPENER_REGISTERED:
                pillow_heif.register_heif_opener()
                _OPENER_REGISTERED = True
    return Image, ImageOps


def convert_heif_to_jpeg(data: bytes, *, filename: str = "") -> bytes:
    """Decode HEIC/HEIF bytes into an upright RGB JPEG byte string."""
    label = (filename or "").strip() or "HEIC/HEIF image"
    if not data:
        raise ImageAttachmentError(
            f"Could not decode HEIC/HEIF photo '{label}': the file is empty. "
            "Please export it as JPEG or PNG and attach it again.",
            filename=filename,
        )

    Image, ImageOps = _ensure_heif_opener(label, filename)
    try:
        with Image.open(io.BytesIO(data)) as opened:
            opened.load()
            icc = opened.info.get("icc_profile")
            oriented = ImageOps.exif_transpose(opened)
            if oriented.mode in {"RGBA", "LA", "PA"} or (
                oriented.mode == "P" and "transparency" in (oriented.info or {})
            ):
                rgba = oriented.convert("RGBA")
                rgb = Image.new("RGB", rgba.size, (255, 255, 255))
                rgb.paste(rgba, mask=rgba.getchannel("A"))
            elif oriented.mode != "RGB":
                rgb = oriented.convert("RGB")
            else:
                rgb = oriented
            out = io.BytesIO()
            kwargs: dict[str, Any] = {
                "format": "JPEG",
                "quality": _JPEG_QUALITY,
                "optimize": True,
            }
            if isinstance(icc, (bytes, bytearray)) and icc:
                kwargs["icc_profile"] = bytes(icc)
            rgb.save(out, **kwargs)
            return out.getvalue()
    except ImageAttachmentError:
        raise
    except Exception as exc:
        raise ImageAttachmentError(
            f"Could not decode HEIC/HEIF photo '{label}' ({exc}). "
            "The file may be damaged or unsupported; please export it as JPEG "
            "or PNG and attach it again.",
            filename=filename,
        ) from exc


def normalize_attachment_record_for_vision(record: dict[str, Any]) -> dict[str, Any]:
    """Convert a HEIC/HEIF attachment record to upright JPEG before storage."""
    filename = str(record.get("filename") or "")
    payload, data_mime = _strip_data_url(str(record.get("base64") or ""))
    mime_type = str(record.get("mime_type") or "") or data_mime
    declared = _declared_heif(filename, mime_type)

    if not payload:
        if declared and not record.get("url"):
            label = filename.strip() or "HEIC/HEIF image"
            raise ImageAttachmentError(
                f"Could not decode HEIC/HEIF photo '{label}': no image data was uploaded.",
                filename=filename,
            )
        return record

    if not declared and not is_heif_attachment(record):
        return record

    try:
        raw_bytes = base64.b64decode(payload, validate=True)
    except Exception as exc:
        label = filename.strip() or "HEIC/HEIF image"
        raise ImageAttachmentError(
            f"Could not decode HEIC/HEIF photo '{label}': invalid base64 payload ({exc}).",
            filename=filename,
        ) from exc

    jpeg_bytes = convert_heif_to_jpeg(raw_bytes, filename=filename)
    return {
        **record,
        "type": "image",
        "mime_type": "image/jpeg",
        "filename": _jpeg_filename(filename),
        "base64": base64.b64encode(jpeg_bytes).decode("ascii"),
    }
