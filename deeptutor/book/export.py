"""
Markdown export
===============

Render a compiled book as one self-contained Markdown document.

A generated book that can only be read inside the app it was generated in is
half a deliverable. Markdown is the format that travels: it opens in an editor,
converts to PDF or EPUB with any of the usual tools, and diffs in git.

Every block type gets a text projection. Blocks whose value is inherently
visual (a rendered video, an interactive widget) degrade to their description
plus a pointer rather than being dropped silently — a reader scanning the export
should be able to tell that something was there.
"""

from __future__ import annotations

import re
from typing import Any

from deeptutor.utils.filenames import fit_filename_bytes

from .models import Block, BlockStatus, BlockType, Book, Page, Spine, pages_in_reading_order

_SAFE_FILENAME = re.compile(r"[^\w.-]+")
_WINDOWS_DEVICE_NAME = re.compile(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]")
_MARKDOWN_SUFFIX = ".md"
# Leave room in Windows' 260-unit path limit for the download directory
# and Chromium's temporary .crdownload suffix.
_MAX_FILENAME_UTF16_UNITS = 180

# Structural labels the export adds around generated content. The book's own
# prose is already in its language; these must follow, or a Chinese book exports
# with English scaffolding. Keyed by the same language codes the prompt layer
# uses (deeptutor/services/prompt/language.py), falling back to English.
_LABELS: dict[str, dict[str, str]] = {
    "pt": {
        "takeaway": "Ideia principal",
        "answer": "Resposta",
        "front": "Frente",
        "back": "Verso",
        "sources": "Fontes",
        "chapters": "Capítulos",
        "note": "Nota",
        "untitled_book": "Livro sem título",
        "untitled_chapter": "Capítulo sem título",
        "not_generated": "(Este capítulo ainda não foi gerado.)",
        "omitted": "({kind} omitido — não possui representação em texto.)",
    },
    "en": {
        "takeaway": "Key takeaway",
        "answer": "Answer",
        "front": "Front",
        "back": "Back",
        "sources": "Sources",
        "chapters": "Chapters",
        "note": "Note",
        "untitled_book": "Untitled book",
        "untitled_chapter": "Untitled chapter",
        "not_generated": "(This chapter has not been generated yet.)",
        "omitted": "({kind} omitted — it has no text representation.)",
    },
    "zh": {
        "takeaway": "要点",
        "answer": "答案",
        "front": "正面",
        "back": "背面",
        "sources": "来源",
        "chapters": "章节",
        "note": "提示",
        "untitled_book": "未命名书籍",
        "untitled_chapter": "未命名章节",
        "not_generated": "（本章尚未生成。）",
        "omitted": "（{kind} 无法用文本表示，已省略。）",
    },
    "zh-tw": {
        "takeaway": "重點摘要",
        "answer": "答案",
        "front": "正面",
        "back": "背面",
        "sources": "來源",
        "chapters": "章節",
        "note": "提示",
        "untitled_book": "未命名書籍",
        "untitled_chapter": "未命名章節",
        "not_generated": "（本章尚未產生。）",
        "omitted": "（{kind} 無法以文字表示，已省略。）",
    },
    "fr": {
        "takeaway": "À retenir",
        "answer": "Réponse",
        "front": "Recto",
        "back": "Verso",
        "sources": "Sources",
        "chapters": "Chapitres",
        "note": "Remarque",
        "untitled_book": "Livre sans titre",
        "untitled_chapter": "Chapitre sans titre",
        "not_generated": "(Ce chapitre n’a pas encore été généré.)",
        "omitted": "({kind} omis — aucune représentation textuelle.)",
    },
    "tr": {
        "takeaway": "Ana çıkarım",
        "answer": "Cevap",
        "front": "Ön yüz",
        "back": "Arka yüz",
        "sources": "Kaynaklar",
        "chapters": "Bölümler",
        "note": "Not",
        "untitled_book": "Adsız kitap",
        "untitled_chapter": "Adsız bölüm",
        "not_generated": "(Bu bölüm henüz oluşturulmadı.)",
        "omitted": "({kind} atlandı: metin karşılığı yok.)",
    },
    "it": {
        "takeaway": "Concetto chiave",
        "answer": "Risposta",
        "front": "Fronte",
        "back": "Retro",
        "sources": "Fonti",
        "chapters": "Capitoli",
        "note": "Nota",
        "untitled_book": "Libro senza titolo",
        "untitled_chapter": "Capitolo senza titolo",
        "not_generated": "(Questo capitolo non è ancora stato generato.)",
        "omitted": "({kind} omesso — nessuna rappresentazione testuale.)",
    },
    "hu": {
        "takeaway": "Kulcsgondolat",
        "answer": "Válasz",
        "front": "Előlap",
        "back": "Hátlap",
        "sources": "Források",
        "chapters": "Fejezetek",
        "note": "Megjegyzés",
        "untitled_book": "Névtelen könyv",
        "untitled_chapter": "Névtelen fejezet",
        "not_generated": "(Ez a fejezet még nem készült el.)",
        "omitted": "({kind} kihagyva — nincs szöveges megfelelője.)",
    },
    "ru": {
        "takeaway": "Главная мысль",
        "answer": "Ответ",
        "front": "Лицевая сторона",
        "back": "Оборотная сторона",
        "sources": "Источники",
        "chapters": "Главы",
        "note": "Примечание",
        "untitled_book": "Книга без названия",
        "untitled_chapter": "Глава без названия",
        "not_generated": "(Эта глава ещё не создана.)",
        "omitted": "({kind} пропущено — у этого элемента нет текстового представления.)",
    },
    "es": {
        "takeaway": "Idea clave",
        "answer": "Respuesta",
        "front": "Anverso",
        "back": "Reverso",
        "sources": "Fuentes",
        "chapters": "Capítulos",
        "note": "Nota",
        "untitled_book": "Libro sin título",
        "untitled_chapter": "Capítulo sin título",
        "not_generated": "(Este capítulo aún no se ha generado.)",
        "omitted": "({kind} omitido — no tiene representación en texto.)",
    },
}


def _labels(language: str | None) -> dict[str, str]:
    code = (language or "en").strip().lower().replace("_", "-")
    if code in {"zh-tw", "zh-hk", "zh-mo"} or code.startswith("zh-hant"):
        return _LABELS["zh-tw"]
    return _LABELS.get(code) or _LABELS.get(code.split("-", 1)[0]) or _LABELS["en"]


def export_filename(book: Book) -> str:
    """A filesystem- and header-safe ``.md`` name for *book*."""
    stem = _SAFE_FILENAME.sub("-", (book.title or "book").strip()).strip("-")
    # Windows also reserves device names followed by one or more extensions.
    if _WINDOWS_DEVICE_NAME.fullmatch(stem.partition(".")[0].upper()):
        stem = f"_{stem}"
    stem_units = _MAX_FILENAME_UTF16_UNITS - len(_MARKDOWN_SUFFIX)
    stem = stem.encode("utf-16-le")[: 2 * stem_units].decode("utf-16-le", errors="ignore")
    filename = fit_filename_bytes(f"{stem}{_MARKDOWN_SUFFIX}", suffix=_MARKDOWN_SUFFIX)
    if not filename.removesuffix(_MARKDOWN_SUFFIX).strip("."):
        return f"book{_MARKDOWN_SUFFIX}"
    return filename


def _payload_text(payload: dict[str, Any], *keys: str) -> str:
    """First non-empty string among *keys*."""
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _render_section(payload: dict[str, Any], labels: dict[str, str]) -> str:
    parts: list[str] = []
    intro = _payload_text(payload, "intro")
    if intro:
        parts.append(intro)

    subsections = payload.get("subsections")
    if isinstance(subsections, list):
        for sub in subsections:
            if not isinstance(sub, dict):
                continue
            heading = _payload_text(sub, "heading")
            body = _payload_text(sub, "body")
            if heading:
                parts.append(f"### {heading}")
            if body:
                parts.append(body)

    body = _payload_text(payload, "body")
    if body and not subsections:
        parts.append(body)

    takeaway = _payload_text(payload, "key_takeaway")
    if takeaway:
        parts.append(f"> **{labels['takeaway']}** — {takeaway}")
    return "\n\n".join(parts)


def _render_quiz(payload: dict[str, Any], labels: dict[str, str]) -> str:
    questions = payload.get("questions")
    if not isinstance(questions, list) or not questions:
        return ""
    parts: list[str] = []
    for index, question in enumerate(questions, start=1):
        if not isinstance(question, dict):
            continue
        parts.append(f"**{index}. {_payload_text(question, 'question')}**")
        options = question.get("options")
        if isinstance(options, dict) and options:
            parts.append(
                "\n".join(f"- **{key.upper()}.** {value}" for key, value in options.items())
            )
        answer = _payload_text(question, "correct_answer")
        if answer:
            parts.append(
                f"<details><summary>{labels['answer']}</summary>\n\n{answer}\n\n</details>"
            )
        explanation = _payload_text(question, "explanation")
        if explanation:
            parts.append(f"_{explanation}_")
    return "\n\n".join(parts)


def _render_flash_cards(payload: dict[str, Any], labels: dict[str, str]) -> str:
    cards = payload.get("cards")
    if not isinstance(cards, list) or not cards:
        return ""
    rows = [f"| {labels['front']} | {labels['back']} |", "| --- | --- |"]
    for card in cards:
        if not isinstance(card, dict):
            continue
        front = _payload_text(card, "front").replace("|", "\\|").replace("\n", "<br>")
        back = _payload_text(card, "back").replace("|", "\\|").replace("\n", "<br>")
        rows.append(f"| {front} | {back} |")
    return "\n".join(rows) if len(rows) > 2 else ""


def _render_timeline(payload: dict[str, Any]) -> str:
    events = payload.get("events")
    if not isinstance(events, list) or not events:
        return ""
    lines: list[str] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        date = _payload_text(event, "date")
        title = _payload_text(event, "title")
        description = _payload_text(event, "description")
        head = " — ".join(part for part in (date, title) if part)
        lines.append(f"- **{head}**" + (f"  \n  {description}" if description else ""))
    return "\n".join(lines)


def _fenced_code(code: str, language: str) -> str:
    """Keep literal backtick runs inside the exported code block."""
    longest = max((len(run) for run in re.findall(r"`+", code)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{code}\n{fence}"


def _render_code(payload: dict[str, Any]) -> str:
    code = _payload_text(payload, "code")
    if not code:
        return ""
    language = _payload_text(payload, "language")
    parts = [_fenced_code(code, language)]
    explanation = _payload_text(payload, "explanation")
    if explanation:
        parts.append(explanation)
    return "\n\n".join(parts)


def _render_visual(payload: dict[str, Any], kind: str, labels: dict[str, str]) -> str:
    """Figures, interactives and animations — keep whatever text survives."""
    parts: list[str] = []
    description = _payload_text(payload, "description", "summary")
    if description:
        parts.append(description)

    code = payload.get("code")
    if isinstance(code, dict):
        content = _payload_text(code, "content")
        language = _payload_text(code, "language")
        if content:
            parts.append(_fenced_code(content, language))
    elif _payload_text(payload, "mermaid"):
        parts.append(_fenced_code(_payload_text(payload, "mermaid"), "mermaid"))

    video = _payload_text(payload, "video_url")
    if video:
        parts.append(f"[▶ {kind}]({video})")

    if not parts:
        parts.append("_" + labels["omitted"].format(kind=kind) + "_")
    return "\n\n".join(parts)


def _render_deep_dive(payload: dict[str, Any]) -> str:
    """Suggested follow-up topics.

    The generator emits ``{"topic", "rationale"}`` dicts — never bare strings —
    so a string-only filter matched nothing and dropped the block entirely.
    """
    suggestions = payload.get("suggestions")
    if not isinstance(suggestions, list):
        return ""
    lines: list[str] = []
    for item in suggestions:
        if isinstance(item, str) and item.strip():
            lines.append(f"- {item.strip()}")
        elif isinstance(item, dict):
            topic = _payload_text(item, "topic")
            rationale = _payload_text(item, "rationale")
            if not topic:
                continue
            lines.append(f"- **{topic}**" + (f" — {rationale}" if rationale else ""))
    return "\n".join(lines)


def render_block(block: Block, language: str = "en") -> str:
    """Markdown for one block, or ``""`` when it has nothing to contribute."""
    if block.status != BlockStatus.READY:
        return ""

    payload = block.payload or {}
    labels = _labels(language)
    bridge = _payload_text(payload, "bridge_text")

    if block.type in (BlockType.TEXT, BlockType.USER_NOTE):
        body = _payload_text(payload, "body", "content")
    elif block.type == BlockType.SECTION:
        body = _render_section(payload, labels)
    elif block.type == BlockType.CALLOUT:
        label = _payload_text(payload, "label")
        text = _payload_text(payload, "body")
        body = f"> **{label or labels['note']}** — {text}" if text else ""
    elif block.type == BlockType.QUIZ:
        body = _render_quiz(payload, labels)
    elif block.type == BlockType.FLASH_CARDS:
        body = _render_flash_cards(payload, labels)
    elif block.type == BlockType.TIMELINE:
        body = _render_timeline(payload)
    elif block.type == BlockType.CODE:
        body = _render_code(payload)
    elif block.type in (BlockType.FIGURE, BlockType.CONCEPT_GRAPH):
        body = _render_visual(payload, "figure", labels)
    elif block.type == BlockType.INTERACTIVE:
        body = _render_visual(payload, "interactive widget", labels)
    elif block.type == BlockType.ANIMATION:
        body = _render_visual(payload, "animation", labels)
    elif block.type == BlockType.DEEP_DIVE:
        body = _render_deep_dive(payload)
    else:
        body = _payload_text(payload, "body", "content")

    if not body:
        return ""

    parts: list[str] = []
    if bridge:
        parts.append(bridge)
    # The overview intro already opens with its own H1.
    if block.title and block.type not in (BlockType.TEXT, BlockType.SECTION):
        parts.append(f"#### {block.title}")
    parts.append(body)
    return "\n\n".join(parts)


def render_book_markdown(book: Book, spine: Spine | None, pages: list[Page]) -> str:
    """The whole book as one Markdown document."""
    labels = _labels(book.language)
    out: list[str] = [f"# {book.title or labels['untitled_book']}"]

    if book.description:
        out.append(f"*{book.description}*")

    meta: list[str] = []
    if book.knowledge_bases:
        meta.append(f"**{labels['sources']}:** {', '.join(book.knowledge_bases)}")
    if spine and spine.chapters:
        meta.append(f"**{labels['chapters']}:** {len(spine.chapters)}")
    if meta:
        out.append(" · ".join(meta))

    out.append("---")

    for page in pages_in_reading_order(pages, spine):
        out.append(f"## {page.title or labels['untitled_chapter']}")

        if page.learning_objectives:
            out.append("\n".join(f"- {objective}" for objective in page.learning_objectives))

        rendered = [render_block(block, book.language) for block in page.blocks]
        body = [chunk for chunk in rendered if chunk]
        if body:
            out.extend(body)
        else:
            out.append(f"_{labels['not_generated']}_")

    return "\n\n".join(out).rstrip() + "\n"


__all__ = ["render_block", "render_book_markdown", "export_filename"]
