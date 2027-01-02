"""Render Anki import text without requiring the optional notebook module."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import html
import re
from typing import Any

ANKI_HEADERS: tuple[str, ...] = (
    "#separator:tab",
    "#html:true",
    "#notetype:Basic",
    "#deck column:3",
    "#tags column:4",
    "#guid column:5",
)

_PROTECTED_SPANS = re.compile(
    r"(?P<fence>```[\s\S]*?```)|(?P<code>`[^`]+`)|"
    r"(?P<block_math>\$\$[\s\S]+?\$\$)|"
    # Inline math follows pandoc: no space just inside either $, and no digit
    # right after the closing one, so "$5 and $10" stays literal text. A body
    # padded with spaces still counts when it reads like math (a \command, ^, _
    # or =), as model output often writes "$ \frac{1}{2} $"; the web renderer
    # accepts these too.
    r"(?P<math>(?<!\$)\$(?:(?![\s$])[^$\n]*?[^\s$]"
    r"|(?=[^$\n]*?(?:\\[A-Za-z]|[\^_=]))[^$\n]+?)\$(?!\d))"
)
# Match whole one- or two-character markers touching the text they wrap.
# Spaced operators (2 * 3 * 4) and answer blanks (___) must stay literal.
# A bracketed blank or a blank before sentence punctuation must not open
# emphasis on a later hint. Still allow emphasized punctuation like __?__.
_UNDERSCORE_TEXT = (
    r"(?![)\]}）】」』])"
    r"(?![.,;:!?，。；：！？、…]+(?:\s|_+[^\W_]))"
    r"([^\s_].*?)(?<![\s_])"
)
_BOLD = re.compile(
    r"(?<!\*)\*\*([^\s*].*?)(?<![\s*])\*\*(?!\*)"
    rf"|(?<!_)__{_UNDERSCORE_TEXT}__(?!_)"
)
_ITALIC = re.compile(
    r"(?<!\*)\*([^\s*].*?)(?<![\s*])\*(?!\*)"
    rf"|(?<![A-Za-z0-9_])_{_UNDERSCORE_TEXT}_(?![A-Za-z0-9_])"
)
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_SLUG_SPLIT = re.compile(r"[^\w]+", flags=re.UNICODE)
_SLOT = re.compile(r"\x00(\d+)\x00")


def deck_name(title: str) -> str:
    """Return the Anki deck name ``DeepTutor::<note title>``.

    Args:
        title: Note title. ``::`` is replaced so it cannot create extra decks.

    Returns:
        A sanitised hierarchical deck name.
    """
    cleaned = _CONTROL_CHARS.sub("", (title or "").strip()) or "Untitled"
    cleaned = cleaned.replace("::", " — ")
    return f"DeepTutor::{cleaned}"


def note_tags(title: str) -> str:
    """Return space-separated Anki tags for a note.

    Args:
        title: Note title, turned into a slug after the ``deeptutor`` tag.

    Returns:
        ``deeptutor`` plus an optional title slug.
    """
    slug = _SLUG_SPLIT.sub("-", (title or "").strip())
    slug = re.sub(r"-{2,}", "-", slug).strip("-").lower()
    if not slug or slug == "deeptutor":
        return "deeptutor"
    return f"deeptutor {slug}"


def markdown_to_anki_html(text: str) -> str:
    """Convert card Markdown to minimal HTML Anki can import safely.

    Paragraphs, bold, italic, code, and line breaks are preserved. ``$...$`` /
    ``$$...$$`` become Anki MathJax ``\\(...\\)`` / ``\\[...\\]``. Existing
    markup is escaped so it cannot run as HTML.

    Args:
        text: Flashcard front or back, as stored on the note.

    Returns:
        HTML with no raw tab or newline characters.
    """
    if not text:
        return ""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    slots: list[str] = []

    def stash(fragment: str) -> str:
        slots.append(fragment)
        return f"\x00{len(slots) - 1}\x00"

    def protect(match: re.Match[str]) -> str:
        raw = match.group()
        if match.lastgroup == "fence":
            inner = raw[3:-3]
            # The opening fence line holds the optional info string (language),
            # which is not code; the body starts after that line's newline.
            newline = inner.find("\n")
            code = inner[newline + 1 :] if newline != -1 else inner
            body = html.escape(code.strip("\n")).replace("\n", "<br>")
            return stash(f"<pre><code>{body}</code></pre>")
        if match.lastgroup == "code":
            code = raw[1:-1].replace("\n", " ")
            return stash(f"<code>{html.escape(code)}</code>")
        if match.lastgroup == "block_math":
            # Keep TeX commands separate from the next line when flattening the field.
            math = raw[2:-2].strip().replace("\n", " ")
            return stash(rf"\[{html.escape(math)}\]")
        return stash(rf"\({html.escape(raw[1:-1].strip())}\)")

    # Match spans once: code inside math (or math inside code) is literal,
    # never a nested placeholder. NUL is removed above before reserving slots.
    protected = _PROTECTED_SPANS.sub(protect, normalized)
    escaped = html.escape(protected)
    marked = _BOLD.sub(lambda match: f"<b>{match.group(1) or match.group(2)}</b>", escaped)
    marked = _ITALIC.sub(lambda match: f"<i>{match.group(1) or match.group(2)}</i>", marked)
    html_body = _paragraphs(marked)
    html_body = _SLOT.sub(lambda match: slots[int(match.group(1))], html_body)
    return _anki_field(html_body)


def anki_row(card: Mapping[str, Any]) -> str:
    """Return one complete Basic note; no field can introduce a new row or column."""
    title = str(card.get("page_title", ""))
    front = markdown_to_anki_html(str(card.get("front", "")))
    back = markdown_to_anki_html(str(card.get("back", "")))
    deck = _anki_field(deck_name(title))
    tags = [note_tags(title)]
    for tag in card.get("tags", ()):
        slug = _SLUG_SPLIT.sub("-", str(tag)).strip("-")
        if slug:
            tags.append(slug)
    guid = _anki_field(str(card.get("card_id", "")))
    return "\t".join((front, back, deck, " ".join(tags), guid))


def render_anki_export(cards: Iterable[Mapping[str, Any]]) -> str:
    """Render cards as Anki 2.1.55+ tab-separated import text.

    Args:
        cards: Mapping with ``front``, ``back``, ``page_title``, and ``card_id``.

    Returns:
        UTF-8 text with header lines, one row per card, and a trailing newline.
    """
    lines = [*ANKI_HEADERS, *(anki_row(card) for card in cards)]
    return "\n".join(lines) + "\n"


def _paragraphs(text: str) -> str:
    chunks = re.split(r"\n{2,}", text.strip())
    parts = [f"<p>{chunk.replace(chr(10), '<br>')}</p>" for chunk in chunks if chunk != ""]
    return "".join(parts)


def _anki_field(value: str) -> str:
    return value.replace("\t", " ").replace("\r", "").replace("\n", "")
