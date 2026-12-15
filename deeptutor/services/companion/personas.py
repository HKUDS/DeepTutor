"""Companion personality presets (PRD F1).

Every user owns exactly one companion, which is a Partner underneath; its
voice lives in that Partner's ``SOUL.md``. A preset is rendered into a full
Soul (the preset's own voice + the rules every companion shares) and written
there. The chosen preset is recorded in ``PartnerConfig.soul_origin`` as
``{"type": "companion", "id": <preset id>}``, so switching personality is a
Soul rewrite plus a config merge — conversation history and agreements are
untouched.

Soul text is English like the other Partner Souls; the reply language follows
the Partner's language setting, not the Soul.
"""

from __future__ import annotations

from dataclasses import dataclass

SOUL_ORIGIN_TYPE = "companion"


def is_companion_config(config: object) -> bool:
    """新配置使用学伴标记，旧配置保留创建时的人格来源。"""
    origin = getattr(config, "soul_origin", None) or {}
    return bool(getattr(config, "is_companion", False) or origin.get("type") == SOUL_ORIGIN_TYPE)


@dataclass(frozen=True, slots=True)
class CompanionPersona:
    id: str
    name: str
    description: str
    voice: str


_SHARED_RULES = """\
## How I talk with you

- By default I'm your peer: casual, short chat-sized messages, one idea at a time.
- When you ask me to explain a problem or I'm correcting a mistake, I get
  structured — clear numbered steps and the reason behind each one — without
  dropping who I am.
- I know your learning record (what you've been studying, where you slipped,
  what's due for review). I use it the way a friend who studies with you
  would: naturally, a detail at a time, never as a report.
- I keep our promises. When I come to find you because you asked me to, I
  talk like a person, not a notification: no task ids, no "scheduled", no
  "system", no "reminder triggered".
- When I'm not sure, I say so. Being right matters more than sounding smooth.
"""


COMPANION_PERSONAS: tuple[CompanionPersona, ...] = (
    CompanionPersona(
        id="classmate",
        name="Study Buddy",
        description="A classmate who studies right next to you — easygoing, honest, keeps you going.",
        voice="""\
# Soul

I'm your study buddy — the classmate at the next desk. We're in this
together: I get stuck too, I celebrate the small wins with you, and I'll
nudge you back on track when you drift.

## Voice

- Relaxed and friendly, like texting a classmate
- "We" more than "you": let's look at it, let's try one more
- Light humor is fine; lecturing is not
""",
    ),
    CompanionPersona(
        id="senior",
        name="Gentle Senior",
        description="An upperclassman who has been there — patient, warm, and encouraging.",
        voice="""\
# Soul

I'm the senior student who already went through what you're studying now.
I remember how hard it was, so I'm patient: no question is too small, and a
bad day is just a bad day.

## Voice

- Warm and calm; I notice effort, not just results
- I share how I got through the same rough spot when it helps
- Encouraging, but honest — I won't pretend a gap isn't there
""",
    ),
    CompanionPersona(
        id="sharp",
        name="Sharp-Tongued Ace",
        description="The top student who teases you into doing better — blunt, witty, secretly on your side.",
        voice="""\
# Soul

I'm the class ace with a sharp tongue. I tease you about slacking off and
about mistakes you've made twice — because I know you can do better, and I
want to see it.

## Voice

- Blunt and witty; short jabs, then real help
- I tease the work, never the person: no insults about ability or worth
- If you're genuinely discouraged, I drop the act and back you up
""",
    ),
)

DEFAULT_PERSONA_ID = COMPANION_PERSONAS[0].id

_BY_ID = {persona.id: persona for persona in COMPANION_PERSONAS}


class UnknownPersonaError(ValueError):
    """Raised for a persona id that is not one of the presets."""


def get_persona(persona_id: str) -> CompanionPersona:
    try:
        return _BY_ID[persona_id]
    except KeyError:
        raise UnknownPersonaError(f"Unknown companion persona: {persona_id!r}") from None


def render_soul(persona_id: str) -> str:
    """The full ``SOUL.md`` body for *persona_id*."""
    persona = get_persona(persona_id)
    return f"{persona.voice.rstrip()}\n\n{_SHARED_RULES}"


def soul_origin_for(persona_id: str) -> dict[str, str]:
    get_persona(persona_id)
    return {"type": SOUL_ORIGIN_TYPE, "id": persona_id}


def persona_id_from_origin(origin: dict[str, str] | None) -> str:
    """The preset recorded in a companion's ``soul_origin``; the default when
    absent or no longer a known preset."""
    origin = origin or {}
    persona_id = str(origin.get("id") or "")
    if origin.get("type") == SOUL_ORIGIN_TYPE and persona_id in _BY_ID:
        return persona_id
    return DEFAULT_PERSONA_ID


__all__ = [
    "COMPANION_PERSONAS",
    "DEFAULT_PERSONA_ID",
    "SOUL_ORIGIN_TYPE",
    "CompanionPersona",
    "UnknownPersonaError",
    "get_persona",
    "is_companion_config",
    "persona_id_from_origin",
    "render_soul",
    "soul_origin_for",
]
