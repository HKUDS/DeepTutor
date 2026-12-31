"""学伴执行约定或检查联系条件时使用的内部简报。"""

from __future__ import annotations

from zoneinfo import ZoneInfo

from deeptutor.services.companion.contracts import TRIGGER_TYPES, Trigger
from deeptutor.services.prompt.manager import get_prompt_manager

_BRIEF_TAG = "companion_brief"


class UnsupportedTriggerError(ValueError):
    """Raised for a trigger type outside the shared trigger vocabulary."""


def _wrap(body: str) -> str:
    return f"<{_BRIEF_TAG}>\n{body.strip()}\n</{_BRIEF_TAG}>"


def proactive_brief(
    trigger_type: str,
    content: str,
    *,
    scheduled_local: str = "",
    is_late: bool = False,
    late_start: tuple[str, int] | None = None,
    language: str = "en",
) -> str:
    """The model input for a proactive turn of *trigger_type*.

    *content* is what the user agreed to (``Trigger.prompt``);
    *scheduled_local* is the promised time already formatted in the user's
    timezone, e.g. ``"20:00"``.
    """
    # The content is the user's own text; it must not be able to close the brief.
    content = content.replace(f"</{_BRIEF_TAG}>", "").strip()
    if not content:
        raise ValueError("A proactive brief needs the agreement content")
    if trigger_type not in TRIGGER_TYPES:
        raise UnsupportedTriggerError(f"No brief for trigger type {trigger_type!r}")
    prompts = get_prompt_manager().load_prompts("partner", "personal_agent", language)
    lines = [prompts[trigger_type].format(content=content, time=scheduled_local or "—")]
    if trigger_type in {"follow_up_due", "heartbeat_due"}:
        return _wrap(lines[0])
    if late_start is not None:
        started, seconds = late_start
        lines.append(prompts["late_start"].format(started=started, seconds=seconds))
    elif is_late:
        lines.append(prompts["late"])
    lines.append(prompts["visible_focus"])
    return _wrap("\n".join(lines))


def brief_for_trigger(trigger: Trigger, timezone_name: str, *, language: str = "en") -> str:
    """The brief for a :class:`Trigger` handed over by the scheduler, with the
    promised time shown in *timezone_name*."""
    tz = ZoneInfo(timezone_name)
    scheduled_local = trigger.scheduled_at.astimezone(tz).isoformat(timespec="seconds")
    late_start = None
    if trigger.is_late:
        started = trigger.fired_at.astimezone(tz).isoformat(timespec="seconds")
        seconds = int(trigger.fired_at.timestamp() - trigger.scheduled_at.timestamp())
        late_start = started, seconds
    return proactive_brief(
        "custom" if trigger.conditional else trigger.trigger_type,
        trigger.prompt,
        scheduled_local=scheduled_local,
        late_start=late_start,
        language=language,
    )


def greeting_brief() -> str:
    """The model input for the companion's first message, sent once the user
    has picked a personality."""
    return _wrap(
        "The user just met you for the first time. Say hi and tell them, briefly, "
        "what you can do together:\n"
        "- chat about anything they're studying, and explain or quiz when they want;\n"
        '- keep promises — tell you a time (e.g. "remind me at 8 tonight to review '
        "chapter 3\") and you'll come find them;\n"
        "- a daily question picked from what they got wrong or need to review.\n"
        "Speak directly to the learner in your own voice. End with one easy question that invites a reply."
    )


__all__ = ["UnsupportedTriggerError", "brief_for_trigger", "greeting_brief", "proactive_brief"]
