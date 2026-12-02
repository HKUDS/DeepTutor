"""Shrink large images before they are sent to the model.

A conversation re-sends every image it has seen on every turn. One 2 MB
screenshot made each of coco's answers wait about 40 seconds just to upload,
while the same turn without it answered in 2. Anthropic downsizes anything
whose long edge exceeds 1568 px anyway, so sending more only costs time.

Stored attachments are untouched; only the copy sent to the model shrinks.
The result is deterministic, so prompt caching keeps working across turns.
"""

from __future__ import annotations

import base64
import binascii
from collections import OrderedDict
import hashlib
import io
import logging

from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)

MAX_EDGE = 1568
TARGET_BYTES = 400_000
JPEG_QUALITIES = (85, 70)
CACHE_SIZE = 32

_cache: OrderedDict[str, tuple[str, str]] = OrderedDict()


def _encoded(image: Image.Image, fmt: str, **options: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **options)
    return buffer.getvalue()


def _flatten(image: Image.Image) -> Image.Image:
    """RGB on a white background (JPEG has no transparency)."""
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, (255, 255, 255))
        canvas.paste(rgba, mask=rgba.getchannel("A"))
        return canvas
    return image.convert("RGB")


def _shrink(raw: bytes) -> tuple[bytes, str] | None:
    with Image.open(io.BytesIO(raw)) as opened:
        if getattr(opened, "is_animated", False):
            return None  # keep animations as they are
        image = opened.copy()
    image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    png = _encoded(image, "PNG", optimize=True)
    if len(png) <= TARGET_BYTES:
        return png, "image/png"
    rgb = _flatten(image)
    best = png
    for quality in JPEG_QUALITIES:
        best = _encoded(rgb, "JPEG", quality=quality, optimize=True)
        if len(best) <= TARGET_BYTES:
            break
    return best, "image/jpeg"


def shrink_image(b64: str, mime: str) -> tuple[str, str]:
    """(base64, mime) of an image small enough to send quickly; the input if already small."""
    if len(b64) * 3 // 4 <= TARGET_BYTES:
        return b64, mime
    key = hashlib.sha256(b64.encode("ascii", "ignore")).hexdigest()
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    result = (b64, mime)
    try:
        shrunk = _shrink(base64.b64decode(b64, validate=False))
        if shrunk is not None and len(shrunk[0]) < len(b64) * 3 // 4:
            result = (base64.b64encode(shrunk[0]).decode("ascii"), shrunk[1])
    except (UnidentifiedImageError, binascii.Error, OSError, ValueError) as exc:
        logger.debug("Image left as is: %s", type(exc).__name__)
    _cache[key] = result
    if len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)
    return result
