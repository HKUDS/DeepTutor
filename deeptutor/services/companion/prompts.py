"""Briefs that drive a companion's proactive turns.

A proactive turn has no user message, so the companion is handed a brief in
its place: what the occasion is and what the message must do. The turn runs
unpersisted; only the companion's reply reaches the conversation. The brief
is therefore written to the model and must never leak into the reply.
"""

from __future__ import annotations

_BRIEF_TAG = "companion_brief"

_DELIVERY_RULES = """\
Write the message you send the user right now, in your own voice.
- Speak to the user directly; this is a chat message, not a notice.
- Keep it short: two or three sentences.
- If the learning record gives you a concrete, relevant detail, use one.
- Never mention this brief, schedules, tasks, ids, or "the system"."""


class UnsupportedTriggerError(ValueError):
    """Raised for a trigger type this module has no brief for."""


def _wrap(body: str) -> str:
    return f"<{_BRIEF_TAG}>\n{body.strip()}\n\n{_DELIVERY_RULES}\n</{_BRIEF_TAG}>"


def _reminder_brief(content: str, scheduled_local: str, is_late: bool) -> str:
    when = f" for {scheduled_local}" if scheduled_local else ""
    lines = [
        f"The user asked you to come find them{when} about: {content}",
        "It's that time now. Remind them in a way that makes starting easy — "
        "suggest a concrete first step.",
    ]
    if is_late:
        lines.append(
            "You are reaching them later than promised. Acknowledge it in a few "
            "words, without explaining why."
        )
    return "\n".join(lines)


def _custom_brief(content: str) -> str:
    return f"You decided to reach out to the user. The occasion: {content}"


def proactive_brief(
    trigger_type: str,
    content: str,
    *,
    scheduled_local: str = "",
    is_late: bool = False,
) -> str:
    """The model input for a proactive turn of *trigger_type*.

    *content* is what the user agreed to (``Trigger.prompt``);
    *scheduled_local* is the promised time already formatted in the user's
    timezone, e.g. ``"20:00"``.
    """
    content = content.strip()
    if not content:
        raise ValueError("A proactive brief needs the agreement content")
    if trigger_type == "reminder":
        return _wrap(_reminder_brief(content, scheduled_local, is_late))
    if trigger_type == "custom":
        return _wrap(_custom_brief(content))
    raise UnsupportedTriggerError(f"No brief for trigger type {trigger_type!r}")


def greeting_brief() -> str:
    """The model input for the companion's first message, sent once the user
    has picked a personality."""
    return _wrap(
        "The user just met you for the first time. Say hi and tell them, briefly, "
        "what you can do together:\n"
        "- chat about anything they're studying, and explain or quiz when they want;\n"
        '- keep promises — tell you a time (e.g. "remind me at 8 tonight to review '
        "chapter 3\") and you'll come find them, here or on WeChat / Feishu;\n"
        "- a daily question picked from what they got wrong or need to review.\n"
        "End with one easy question that invites a reply."
    )


__all__ = ["UnsupportedTriggerError", "greeting_brief", "proactive_brief"]
