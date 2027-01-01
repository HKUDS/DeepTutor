"""Unit tests for HEIC/HEIF-to-JPEG attachment normalization (#3160)."""

from __future__ import annotations

import base64
import builtins
import io
import sys

from PIL import Image
import pillow_heif
import pytest

from deeptutor.utils import image_normalization
from deeptutor.utils.image_normalization import (
    ImageAttachmentError,
    convert_heif_to_jpeg,
    is_heif_attachment,
    is_heif_bytes,
    normalize_attachment_record_for_vision,
)


def _quadrant_heic(*, orientation: int = 1, rgba: bool = False) -> bytes:
    pillow_heif.register_heif_opener()
    if rgba:
        buf = io.BytesIO()
        Image.new("RGBA", (20, 10), (255, 0, 0, 128)).save(buf, format="HEIF")
        return buf.getvalue()

    img = Image.new("RGB", (40, 20), (0, 0, 0))
    for x in range(20):
        for y in range(10):
            img.putpixel((x, y), (255, 0, 0))  # TL red
            img.putpixel((x + 20, y), (0, 255, 0))  # TR green
            img.putpixel((x, y + 10), (0, 0, 255))  # BL blue
            img.putpixel((x + 20, y + 10), (255, 255, 0))  # BR yellow
    exif = img.getexif()
    exif[274] = orientation
    buf = io.BytesIO()
    img.save(buf, format="HEIF", exif=exif.tobytes())
    return buf.getvalue()


def test_portrait_heic_converts_to_upright_jpeg() -> None:
    heic = _quadrant_heic(orientation=6)  # 90° CW -> 20x40 portrait
    normalized = normalize_attachment_record_for_vision(
        {
            "type": "file",
            "filename": "IMG_1234.HEIC",
            "mime_type": "",
            "base64": base64.b64encode(heic).decode("ascii"),
            "url": "",
        }
    )
    assert normalized["type"] == "image"
    assert normalized["mime_type"] == "image/jpeg"
    assert normalized["filename"] == "IMG_1234.jpg"

    with Image.open(io.BytesIO(base64.b64decode(normalized["base64"]))) as out:
        assert out.format == "JPEG"
        assert out.size == (20, 40)
        assert out.getexif().get(274) in (None, 1)
        # 90° CW: old BL(blue) -> TL, old TL(red) -> TR
        assert out.getpixel((3, 3))[2] > 180
        assert out.getpixel((16, 3))[0] > 180


def test_rgba_magic_detection_avif_exclusion_and_png_passthrough() -> None:
    rgba_jpeg = convert_heif_to_jpeg(_quadrant_heic(rgba=True), filename="alpha.heic")
    with Image.open(io.BytesIO(rgba_jpeg)) as out:
        assert out.format == "JPEG" and out.mode == "RGB"

    # Mislabeled HEIC caught by `ftyp` magic; AVIF and PNG are left untouched.
    heic_b64 = base64.b64encode(_quadrant_heic()).decode("ascii")
    assert is_heif_attachment({"filename": "x.jpg", "mime_type": "image/jpeg", "base64": heic_b64})
    assert is_heif_bytes(b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00mif1avif") is False

    png_buf = io.BytesIO()
    Image.new("RGB", (4, 4), (1, 2, 3)).save(png_buf, format="PNG")
    png_rec = {
        "type": "image",
        "filename": "diagram.png",
        "mime_type": "image/png",
        "base64": base64.b64encode(png_buf.getvalue()).decode("ascii"),
    }
    assert is_heif_attachment(png_rec) is False
    assert normalize_attachment_record_for_vision(png_rec) == png_rec

    # Quotes and text attachments whose content starts with `ftypheic` are not misclassified.
    spoof_b64 = base64.b64encode(b"\x00\x00\x00\x14ftypheic\x00\x00\x00\x00").decode("ascii")
    assert is_heif_attachment({"type": "quote", "filename": "q.md", "base64": spoof_b64}) is False
    assert (
        is_heif_attachment(
            {
                "type": "file",
                "filename": "notes.txt",
                "mime_type": "text/plain",
                "base64": spoof_b64,
            }
        )
        is False
    )


def test_corrupt_heic_and_missing_decoder_raise_actionable_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ImageAttachmentError) as corrupt:
        convert_heif_to_jpeg(b"damaged-bytes", filename="broken.HEIC")
    assert corrupt.value.error_code == "invalid_attachment"
    assert corrupt.value.retryable is False
    assert "broken.HEIC" in str(corrupt.value)

    real_import = builtins.__import__
    monkeypatch.delitem(sys.modules, "pillow_heif", raising=False)
    monkeypatch.setattr(image_normalization, "_OPENER_REGISTERED", False)
    monkeypatch.setattr(
        builtins,
        "__import__",
        lambda name, *a, **kw: (
            (_ for _ in ()).throw(ImportError("missing"))
            if name == "pillow_heif"
            else real_import(name, *a, **kw)
        ),
    )
    with pytest.raises(ImageAttachmentError, match="pillow-heif"):
        convert_heif_to_jpeg(_quadrant_heic(), filename="IMG_9.HEIC")
