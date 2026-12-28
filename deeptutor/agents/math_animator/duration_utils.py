"""Duration helpers for math animator prompts."""

from __future__ import annotations

import re

# An English unit must end at a word boundary, so the first letter of an
# ordinary word after a number ("3 main ideas", "5 sides") is not read as "m" or
# "s". The same check keeps "ms" (milliseconds) from matching "m".
_SECOND_PATTERN = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?:(?:s|sec|secs|second|seconds)(?![a-z])|秒(?:钟)?)",
    re.IGNORECASE,
)
# A bare "分" is also a minute in the common compound "1分30秒", but alone it
# usually means points ("考了3分"), so it only counts when seconds follow.
_MINUTE_PATTERN = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?:(?:min(?:ute)?s?|m)(?![a-z])|分钟|分(?=\s*\d+(?:\.\d+)?\s*秒))",
    re.IGNORECASE,
)


def parse_target_duration_seconds(text: str) -> float | None:
    """Parse explicit duration target from user text."""
    raw = str(text or "").strip()
    if not raw:
        return None

    candidates: list[float] = []
    for match in _SECOND_PATTERN.finditer(raw):
        try:
            candidates.append(float(match.group("value")))
        except (TypeError, ValueError):
            continue
    for match in _MINUTE_PATTERN.finditer(raw):
        try:
            duration = float(match.group("value")) * 60.0
            seconds_match = _SECOND_PATTERN.match(raw[match.end() :].lstrip())
            if seconds_match:
                duration += float(seconds_match.group("value"))
            candidates.append(duration)
        except (TypeError, ValueError):
            continue
    if not candidates:
        return None
    return max(candidates)
