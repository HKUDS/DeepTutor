"""The thinking levels a model takes, as its vendor documents them.

Models listed here answer HTTP 400 to a level they do not have. Every request
goes through :func:`nearest_level`, so a level saved for another model, or
"off" on a model that always thinks, becomes the closest one this model takes.

``VENDOR_LEVELS`` in ``web/lib/reasoning-effort.ts`` is the same table for the
settings page; change both together.
"""

from __future__ import annotations

import re

_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_OFF = frozenset({"none", "minimal", "minimum"})
_LOW_TO_MAX = ("low", "medium", "high", "xhigh", "max")

_VENDOR_LEVELS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = tuple(
    (re.compile(rf"(?<![a-z0-9-])(?:{pattern})"), levels)
    for pattern, levels in (
        # https://developers.openai.com/api/docs/guides/reasoning
        (r"gpt-6-(?:luna|sol)(?![a-z])|gpt-5\.6-sol", ("none", *_LOW_TO_MAX)),
        (r"gpt-6(?![0-9])", _LOW_TO_MAX),
        # https://platform.claude.com/docs/en/build-with-claude/thinking/reference/configuration
        (r"claude-(?:fable|mythos)-5|claude-(?:opus|sonnet)-5[.-][5-9](?![0-9])", _LOW_TO_MAX),
        (r"claude-opus-4[.-][78](?![0-9])|claude-(?:opus|sonnet|haiku)-5", ("none", *_LOW_TO_MAX)),
        # https://aistudio.google.com/docs/openai
        (r"gemini-helium", ("minimal", "low", "medium", "high", "xhigh")),
        (r"gemini-4-(?:neon|hydrogen)", ("low", "medium", "high", "xhigh")),
        (r"gemini-4(?![0-9])", ("low", "medium", "high")),
        # https://docs.bigmodel.cn/cn/guide/capabilities/thinking-mode
        (
            r"glm-5\.(?:3(?:-flash|-flashx|-flashx-legal|-prime)?|4)$",
            ("low", "high", "max"),
        ),
        # https://platform.kimi.com/docs/guide/use-reasoning-effort
        (r"(?:kimi-)?k3\.2-flash", _LOW_TO_MAX),
        (r"(?:kimi-)?k3(?:\.1)?(?![.0-9a-z])", ("low", "high", "max")),
        # https://platform.minimax.io/docs/api-reference/text-openai-api
        (r"minimax-(?:m4(?:-highspeed)?|m3\.1-flash)$", _LOW_TO_MAX),
    )
)

# Gateways that put their own switch in front of the models they host.
_OWN_SWITCH = frozenset(
    {
        "dashscope",
        "siliconflow",
        "volcengine",
        "volcengine_coding_plan",
        "byteplus",
        "byteplus_coding_plan",
    }
)


def vendor_levels(provider: str | None, model: str | None) -> tuple[str, ...]:
    """The levels *model* takes from *provider*, lowest first, or ``()`` if unknown."""
    name = (model or "").strip().lower().rsplit("/", 1)[-1]
    if (provider or "").strip().lower() in _OWN_SWITCH and "glm" not in name:
        return ()
    return next((levels for pattern, levels in _VENDOR_LEVELS if pattern.search(name)), ())


def nearest_level(levels: tuple[str, ...], effort: str | None) -> str | None:
    """The level to send for *effort*, or ``None`` to leave the model's default."""
    wanted = (effort or "").strip().lower()
    if wanted in _OFF:
        return levels[0]
    if wanted not in _ORDER:
        return None
    rank = _ORDER.index(wanted)
    return next((level for level in levels if _ORDER.index(level) >= rank), levels[-1])


def responses_effort(provider: str | None, model: str | None, effort: str | None) -> str | None:
    """``reasoning.effort`` for the Responses API, or ``None`` to leave it out."""
    levels = vendor_levels(provider, model)
    if levels:
        return nearest_level(levels, effort)
    return effort if effort and effort.lower() != "none" else None


__all__ = ["nearest_level", "responses_effort", "vendor_levels"]
