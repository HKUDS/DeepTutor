"""Size, length and aspect ratio of generated media, in one vocabulary.

Tools and Settings say what they want in ordinary words: ``1024x1024``, ``2K``,
``16:9``, ``5`` seconds, ``720p``. Vendors each want something else: pixels
within a range, one of a few presets, or a tier next to a ratio. Adapters read
the request through this module and spell the answer their vendor's way.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import math
import re

from deeptutor.services.generation_http import GenerationProviderError

_PIXELS = re.compile(r"(\d{1,5})\s*[x*×]\s*(\d{1,5})", re.IGNORECASE)
_RATIO = re.compile(r"(\d{1,4})\s*:\s*(\d{1,4})")
_K_TIER = re.compile(r"(\d(?:\.\d)?)\s*k\b", re.IGNORECASE)
_P_TIER = re.compile(r"(\d{3,4})\s*p\b", re.IGNORECASE)
_SNAPSHOT = re.compile(r"-(?:\d{4}-\d{2}-\d{2}|\d{6,8})$")
_SECONDS = re.compile(r"^(-?\d+)(?:\.0+)?\s*(?:s|sec|secs|seconds?)?$", re.IGNORECASE)


def model_family(model: str) -> str:
    """The model name without a dated snapshot, for looking its limits up.

    A name nobody listed has no limits: a newer model must not inherit the
    restrictions of the one it replaces.
    """
    return _SNAPSHOT.sub("", model.strip().lower())


@dataclass(frozen=True)
class Shape:
    """Any mix of exact pixels, a tier (``2K``, ``720P``) and a ratio."""

    width: int = 0
    height: int = 0
    tier: str = ""
    ratio: str = ""

    @property
    def aspect(self) -> float:
        """Width over height, ``0`` when nobody asked for one."""
        if self.width and self.height:
            return self.width / self.height
        if self.ratio:
            across, down = (int(part) for part in self.ratio.split(":"))
            return across / down if down else 0.0
        return 0.0

    def nearest_ratio(self, choices: Iterable[str]) -> str:
        """The listed ratio closest to the one asked for, or nothing."""
        if not self.aspect:
            return ""
        return min(choices, key=lambda ratio: _distance(Shape(ratio=ratio).aspect, self.aspect))

    def nearest_size(self, choices: Iterable[str]) -> str:
        """The preset closest in shape first and in area second, or nothing."""
        aspect, area = self.aspect or 1.0, self.area(0)
        if not self.aspect and not area:
            return ""

        def rank(size: str) -> tuple[float, float]:
            preset = parse_shape(size)
            distance = _distance(preset.aspect, aspect)
            return round(distance, 2), abs(preset.width * preset.height - area) if area else 0

        return min(choices, key=rank)

    def area(self, default: int) -> int:
        """Pixels in the picture: exact, implied by the tier, or *default*."""
        if self.width and self.height:
            return self.width * self.height
        if self.tier.endswith("K"):
            return round(float(self.tier[:-1]) * 1024) ** 2
        return default

    def tier_of(self, choices: Iterable[str], default: str = "") -> str:
        """The smallest listed ``K`` tier that holds the picture asked for."""
        area = self.area(0)
        if not area:
            return default
        ordered = sorted(choices, key=lambda tier: float(tier.lower().rstrip("k")))
        for tier in ordered:
            # A 1792x1024 picture is a 1K one: a tier bounds the area only roughly.
            if area <= (float(tier.lower().rstrip("k")) * 1024) ** 2 * 1.8:
                return tier
        return ordered[-1]


def _distance(one: float, other: float) -> float:
    return abs(math.log(one / other)) if one and other else math.inf


def parse_shape(text: str) -> Shape:
    """Read a configured size. ``auto`` and nothing both mean no preference."""
    text = (text or "").strip()
    if not text or text.lower() == "auto":
        return Shape()
    pixels, ratio = _PIXELS.search(text), _RATIO.search(text)
    tier = ""
    if found := _K_TIER.search(text):
        tier = f"{float(found.group(1)):g}K"
    elif found := _P_TIER.search(text):
        tier = f"{found.group(1)}P"
    shape = Shape(
        width=int(pixels.group(1)) if pixels else 0,
        height=int(pixels.group(2)) if pixels else 0,
        tier=tier,
        ratio=f"{int(ratio.group(1))}:{int(ratio.group(2))}" if ratio else "",
    )
    if shape == Shape():
        raise GenerationProviderError(
            f"The size {text!r} is not understood. Use pixels (1024x1024), a tier (2K) "
            "or an aspect ratio (16:9)."
        )
    return shape


@dataclass(frozen=True)
class PixelLimits:
    """What a model accepts as an exact size."""

    min_area: int = 0
    max_area: int = 0
    min_edge: int = 0
    max_edge: int = 0
    multiple: int = 1
    max_ratio: float = 0.0

    def fit(self, shape: Shape, default_area: int = 1024 * 1024) -> tuple[int, int]:
        """The size asked for, moved into the accepted range with its shape kept."""
        if shape.width and shape.height and self.accepts(shape.width, shape.height):
            return shape.width, shape.height
        aspect = shape.aspect or 1.0
        if self.max_ratio:
            aspect = min(max(aspect, 1 / self.max_ratio), self.max_ratio)
        area = float(shape.area(default_area))
        area = max(area, self.min_area)
        if self.max_area:
            area = min(area, self.max_area)
        width = math.sqrt(area * aspect)
        height = width / aspect
        if self.max_edge and max(width, height) > self.max_edge:
            shrink = self.max_edge / max(width, height)
            width, height = width * shrink, height * shrink
        if self.min_edge and min(width, height) < self.min_edge:
            grow = self.min_edge / min(width, height)
            width, height = width * grow, height * grow
            if self.max_edge:
                width, height = min(width, self.max_edge), min(height, self.max_edge)
        for rounding in (round, math.floor, math.ceil):
            fitted = tuple(
                max(self.multiple, rounding(round(edge, 6) / self.multiple) * self.multiple)
                for edge in (width, height)
            )
            if self.accepts(*fitted):
                break
        return int(fitted[0]), int(fitted[1])

    def accepts(self, width: int, height: int) -> bool:
        area, edges = width * height, (width, height)
        return (
            area >= self.min_area
            and (not self.max_area or area <= self.max_area)
            and min(edges) >= self.min_edge
            and (not self.max_edge or max(edges) <= self.max_edge)
            and all(edge % self.multiple == 0 for edge in edges)
            and (not self.max_ratio or max(edges) <= min(edges) * self.max_ratio * 1.01)
        )


@dataclass(frozen=True)
class VideoAsk:
    """A video request: shape, whole seconds and a lower-case tier (``720p``, ``4k``)."""

    ratio: str = ""
    seconds: int | None = None
    tier: str = ""


def read_video_ask(aspect_ratio: str, duration: str, resolution: str) -> VideoAsk:
    """Read the three video settings. ``1280x720`` counts as 720p at 16:9."""
    shape = parse_shape(resolution)
    ratio = aspect_ratio.strip().lower()
    tier = shape.tier.lower()
    if shape.width and shape.height:
        tier = f"{min(shape.width, shape.height)}p"
        ratio = ratio or shape.nearest_ratio(("16:9", "9:16", "1:1", "4:3", "3:4", "21:9"))
    seconds = None
    if duration.strip():
        found = _SECONDS.match(duration.strip())
        if not found:
            raise GenerationProviderError(
                f"The video length {duration!r} is not a whole number of seconds."
            )
        seconds = int(found.group(1))
    return VideoAsk(ratio=ratio, seconds=seconds, tier=tier)


@dataclass(frozen=True)
class VideoLimits:
    """What a video model accepts. Empty means the vendor decides."""

    tiers: tuple[str, ...] = ()
    ratios: tuple[str, ...] = ()
    seconds: tuple[int, ...] | range = ()
    # Whether ``-1`` lets the model choose the length.
    auto_length: bool = False

    def check(self, ask: VideoAsk, model: str) -> VideoAsk:
        """Spell the request the vendor's way, or say what the model accepts."""
        seconds = ask.seconds
        allowed = self.seconds
        if seconds is not None and allowed and seconds not in allowed:
            if not (self.auto_length and seconds == -1):
                span = (
                    f"{allowed[0]}-{allowed[-1]}"
                    if isinstance(allowed, range)
                    else " or ".join(map(str, allowed))
                )
                raise GenerationProviderError(
                    f"{model} makes videos of {span} seconds, not {seconds}."
                )
        return VideoAsk(
            ratio=_pick(ask.ratio, self.ratios, "aspect ratio", model),
            seconds=seconds,
            tier=_pick(ask.tier, self.tiers, "resolution", model),
        )


def _pick(value: str, choices: tuple[str, ...], what: str, model: str) -> str:
    if not value or not choices:
        return value
    for choice in choices:
        if choice.lower() == value.lower():
            return choice
    raise GenerationProviderError(
        f"{model} does not support the {what} {value}. Choose one of: {', '.join(choices)}."
    )


__all__ = [
    "PixelLimits",
    "Shape",
    "VideoAsk",
    "VideoLimits",
    "model_family",
    "parse_shape",
    "read_video_ask",
]
