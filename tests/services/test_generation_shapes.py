"""One size vocabulary for every image and video vendor."""

from __future__ import annotations

import pytest

from deeptutor.services.generation_http import GenerationProviderError
from deeptutor.services.generation_shapes import (
    PixelLimits,
    Shape,
    VideoAsk,
    VideoLimits,
    model_family,
    parse_shape,
    read_video_ask,
)


@pytest.mark.parametrize(
    ("text", "shape"),
    [
        ("", Shape()),
        ("auto", Shape()),
        ("1024x1536", Shape(width=1024, height=1536)),
        ("1024*1536", Shape(width=1024, height=1536)),
        ("2k", Shape(tier="2K")),
        ("1.5K", Shape(tier="1.5K")),
        ("16:9", Shape(ratio="16:9")),
        ("2K 16:9", Shape(tier="2K", ratio="16:9")),
        ("1080p", Shape(tier="1080P")),
    ],
)
def test_parse_shape(text: str, shape: Shape) -> None:
    assert parse_shape(text) == shape


def test_unreadable_sizes_say_what_works() -> None:
    with pytest.raises(GenerationProviderError, match="1024x1024.*2K.*16:9"):
        parse_shape("large")


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ("1024x1024", (1280, 1280)),  # too small: grown with its shape kept
        ("1280x1280", (1280, 1280)),  # accepted: sent as typed
        ("4096x4096", (1440, 1440)),
        ("16:9", (1707, 960)),
    ],
)
def test_fit_moves_a_size_into_the_accepted_range(size: str, expected: tuple[int, int]) -> None:
    limits = PixelLimits(min_area=1280**2, max_area=1440**2, max_ratio=4)
    width, height = limits.fit(parse_shape(size))
    assert limits.accepts(width, height)
    assert (width, height) == expected


@pytest.mark.parametrize("size", ["1792x1024", "300x3000", "10x10", "9:16", "8000x8000", "4K"])
@pytest.mark.parametrize(
    "limits",
    [
        PixelLimits(min_area=655_360, max_area=8_294_400, max_edge=3840, multiple=16, max_ratio=3),
        PixelLimits(min_edge=512, max_edge=2048, multiple=16, max_area=2**21),
        PixelLimits(min_edge=256, max_edge=1440, multiple=32),
    ],
)
def test_fitted_sizes_are_always_accepted(size: str, limits: PixelLimits) -> None:
    assert limits.accepts(*limits.fit(parse_shape(size)))


def test_nearest_choices() -> None:
    shape = parse_shape("1792x1024")
    assert shape.nearest_ratio(("1:1", "16:9", "4:3")) == "16:9"
    assert shape.nearest_size(("1328x1328", "1664x928", "928x1664")) == "1664x928"
    assert shape.tier_of(("1K", "2K", "4K")) == "1K"
    assert parse_shape("2048x2048").tier_of(("1K", "2K", "4K")) == "2K"
    assert parse_shape("").tier_of(("1K", "2K")) == ""


@pytest.mark.parametrize(
    ("ratio", "duration", "resolution", "ask"),
    [
        ("", "", "", VideoAsk()),
        ("16:9", "5", "720p", VideoAsk("16:9", 5, "720p")),
        ("", "5s", "1280x720", VideoAsk("16:9", 5, "720p")),
        ("9:16", "8 seconds", "4K", VideoAsk("9:16", 8, "4k")),
        ("adaptive", "-1", "", VideoAsk("adaptive", -1, "")),
    ],
)
def test_read_video_ask(ratio: str, duration: str, resolution: str, ask: VideoAsk) -> None:
    assert read_video_ask(ratio, duration, resolution) == ask


def test_video_length_has_to_be_whole_seconds() -> None:
    with pytest.raises(GenerationProviderError, match="whole number of seconds"):
        read_video_ask("", "a bit", "")


def test_video_limits_spell_and_refuse() -> None:
    limits = VideoLimits(("720P", "1080P"), ("16:9",), range(4, 16), auto_length=True)
    assert limits.check(VideoAsk("16:9", 5, "720p"), "m") == VideoAsk("16:9", 5, "720P")
    assert limits.check(VideoAsk(seconds=-1), "m").seconds == -1
    with pytest.raises(GenerationProviderError, match="4-15 seconds, not 30"):
        limits.check(VideoAsk(seconds=30), "m")
    with pytest.raises(
        GenerationProviderError, match="resolution 480p. Choose one of: 720P, 1080P"
    ):
        limits.check(VideoAsk(tier="480p"), "m")
    with pytest.raises(GenerationProviderError, match="aspect ratio 1:1"):
        limits.check(VideoAsk("1:1"), "m")


@pytest.mark.parametrize(
    ("model", "family"),
    [
        ("doubao-seedance-2-6-flash-261215", "doubao-seedance-2-6-flash"),
        ("wan2.7-t2v-2026-06-12", "wan2.7-t2v"),
        ("MiniMax-Hailuo-02", "minimax-hailuo-02"),
    ],
)
def test_model_family_drops_only_the_snapshot(model: str, family: str) -> None:
    assert model_family(model) == family
