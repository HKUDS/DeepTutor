from __future__ import annotations

import base64
import io
import os
from types import SimpleNamespace

from PIL import Image

from deeptutor.coco.images import MAX_EDGE, TARGET_BYTES, shrink_image


def _b64(image: Image.Image, fmt: str = "PNG") -> str:
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _noisy(size: tuple[int, int], mode: str = "RGB") -> Image.Image:
    """Random pixels: incompressible, so the PNG is several megabytes."""
    channels = len(mode)
    return Image.frombytes(mode, size, os.urandom(size[0] * size[1] * channels))


def _open(b64: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(b64)))


def test_small_images_are_sent_as_they_are() -> None:
    small = _b64(Image.new("RGB", (400, 300), "white"))
    assert shrink_image(small, "image/png") == (small, "image/png")


def test_big_screenshots_shrink_to_the_size_the_model_uses() -> None:
    big = _b64(_noisy((2400, 1600)))
    assert len(big) * 3 // 4 > TARGET_BYTES
    out, mime = shrink_image(big, "image/png")
    assert mime == "image/jpeg"
    # Noise is JPEG's worst case; real screenshots land far below the target.
    assert len(out) < len(big) // 4
    assert max(_open(out).size) == MAX_EDGE


def test_transparent_images_are_flattened_on_white() -> None:
    image = _noisy((2000, 2000), "RGBA")
    out, mime = shrink_image(_b64(image), "image/png")
    assert mime == "image/jpeg" and _open(out).mode == "RGB"


def test_simple_big_png_stays_png() -> None:
    blank = Image.new("RGB", (3000, 2000), "white")
    for x in range(0, 3000, 7):  # some lines so it is not trivially tiny
        blank.paste((0, 0, 0), (x, 0, x + 1, 2000))
    raw = _b64(blank, "BMP")  # uncompressed source, well over the target
    out, mime = shrink_image(raw, "image/bmp")
    assert mime == "image/png" and max(_open(out).size) == MAX_EDGE


def test_unreadable_data_is_left_alone() -> None:
    junk = base64.b64encode(b"not an image" * 50_000).decode("ascii")
    assert shrink_image(junk, "image/png") == (junk, "image/png")


def test_anthropic_messages_carry_the_shrunk_copy() -> None:
    from deeptutor.services.llm.multimodal import _inject_images

    big = _b64(_noisy((2400, 1600)))
    messages = [{"role": "user", "content": "看这道题"}]
    attachment = SimpleNamespace(mime_type="image/png", base64=big, url="", historical=True)
    _inject_images(messages, 0, [attachment], anthropic=True, require_base64=True)
    (image_part,) = [part for part in messages[0]["content"] if part["type"] == "image"]
    assert image_part["source"]["media_type"] == "image/jpeg"
    assert len(image_part["source"]["data"]) < len(big) // 4


def test_replayed_history_drops_stale_reattachments_and_shrinks_uploads() -> None:
    from deeptutor.coco.images import tidy_replayed_images
    from deeptutor.services.llm.multimodal import PRIOR_IMAGE_NOTE

    big = _b64(_noisy((2400, 1600)))
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": big}}
    history = [
        {"role": "user", "content": [{"type": "text", "text": "这题不会"}, image]},
        {"role": "assistant", "content": "先看图"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "接下来"},
                {"type": "text", "text": PRIOR_IMAGE_NOTE},
                image,
            ],
        },
        {"role": "assistant", "content": "好"},
    ]
    tidied = tidy_replayed_images(history)
    upload = tidied[0]["content"][1]
    assert upload["source"]["media_type"] == "image/jpeg"  # the upload stays, shrunk
    assert len(upload["source"]["data"]) < len(big) // 4
    assert tidied[2]["content"] == [{"type": "text", "text": "接下来"}]  # re-attachment gone
    assert tidied[1] == history[1] and history[2]["content"][2] is image  # input untouched


def test_replayed_openai_images_shrink_too() -> None:
    from deeptutor.coco.images import tidy_replayed_images

    big = _b64(_noisy((2400, 1600)))
    part = {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{big}"}}
    (message,) = tidy_replayed_images([{"role": "user", "content": [part]}])
    url = message["content"][0]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,") and len(url) < len(big) // 4
