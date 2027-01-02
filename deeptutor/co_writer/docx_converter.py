"""Markdown <-> DOCX conversion for Co-Writer interchange.

``python-docx`` is imported lazily so importing the API surface does not pull
the OOXML stack into memory; see
``tests/runtime/test_api_import_memory_boundary.py``.
"""

from __future__ import annotations

from collections import deque
from io import BytesIO
import logging
import re
from typing import Any, Callable, Iterator
import zipfile

logger = logging.getLogger(__name__)

_OOXML_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0"
_DOCX_MAX_MEMBERS = 4096
_DOCX_MAX_MEMBER_BYTES = 20 * 1024 * 1024
_DOCX_MAX_TOTAL_UNCOMPRESSED = 200 * 1024 * 1024
_DOCX_MAX_COMPRESSION_RATIO = 200.0
_MAX_MARKDOWN_CHARS = 600_000

_HYPERLINK_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
_CODE_FONTS = {"consolas", "courier new", "courier", "menlo", "monaco", "cascadia mono"}
_CODE_FONT = "Consolas"
_XML_INVALID_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

_HEADING_STYLES = {
    "title": 1,
    "heading 1": 1,
    "heading 2": 2,
    "heading 3": 3,
    "heading 4": 4,
    "heading 5": 5,
    "heading 6": 6,
    "subtitle": 2,
}
_QUOTE_STYLES = {"quote", "intense quote", "blockquote"}

# Word numbering formats that should render as an ordered list.
_ORDERED_NUM_FMTS = {
    "decimal",
    "decimalzero",
    "lowerletter",
    "upperletter",
    "lowerroman",
    "upperroman",
    "ordinal",
    "ordinaltext",
    "cardinaltext",
    "decimalenclosedcircle",
    "decimalenclosedparen",
}

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_MD_UL_RE = re.compile(r"^[-*+]\s+(.*)$")
# CommonMark allows at most nine digits, so a longer number is text.
_MD_OL_RE = re.compile(r"^(\d{1,9})[.)]\s+(.*)$")
_MD_QUOTE_RE = re.compile(r"^>\s?(.*)$")
_MD_HR_RE = re.compile(r"^(-{3,}|\*{3,}|_{3,})$")
_MD_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
_MD_FENCE_RE = re.compile(r"^`{3,}")

_UNPARSEABLE_ROW_CELL = "(unparseable row)"
# ``**`` stays permissive around spaces and punctuation because the Notes
# editor saves bold selections as ``** 重点 **`` and ``**Note: **``. Other
# markers need boundaries: spaced operators (``2 * 3 * 4``), intraword
# multiplication (``2*3*4``), and blank runs (``_____``) are literal text.
# Underscore emphasis also avoids punctuation/blank markers that would swallow
# a nearby hint (``Fill __. __Hint__``), while a closing ``__`` may still start
# a blank directly after a bold label (``__姓名：______``).
_INLINE_RE = re.compile(
    r"\[(?P<link_text>[^\]\n]*)\]\((?P<link_href>[^)\s]*)\)"
    r"|`(?P<code>[^`\n]+)`"
    r"|(?<!\*)\*\*\*(?!\*)(?!\s)(?P<bi>[^\n]+?)(?<!\s)\*\*\*(?!\*)"
    r"|(?:(?<!\*)\*\*(?!\*)|(?<=\*)\*\*(?![\s*]))(?P<b1>[^\n]+?)(?<!\*)\*\*"
    r"|(?<!\w)__(?!_)(?P<b2>"
    r"(?![)\]}）】」』])"
    r"(?![.,;:!?，。；：！？、…]+(?:\s|_+[^\W_]))"
    r"[^\s_][^\n]*?)(?<![\s_])__(?![^\W_])"
    r"|~~(?P<strike>[^\n]+?)~~"
    r"|(?<![A-Za-z0-9])\*(?![\s*])(?P<i1>[^\n]+?)(?<![\s*])\*(?![A-Za-z0-9])"
    r"|(?<!\w)_(?!_)(?P<i2>"
    r"(?![)\]}）】」』])"
    r"(?![.,;:!?，。；：！？、…]+(?:\s|_+[^\W_]))"
    r"[^\s_][^\n]*?)(?<![\s_])_(?!\w)"
)
# Characters we escape when emitting markdown, and honour when parsing it.
_ESCAPABLE = set("\\`*_[]~|<>#+-.!()")
_ESCAPE_RE = re.compile(r"([\\`*_\[\]~|])")
# A "|" not preceded by an odd number of backslashes.
_UNESCAPED_PIPE_RE = re.compile(r"(?<!\\)(?:\\\\)*\|")
_MASK = "\x00"
# LaTeX between math delimiters is source text, not Markdown: ``_`` and ``*``
# are not emphasis there and ``\\`` is a line break, not an escaped backslash.
# As in Pandoc, a single ``$`` opens math only before a non-space and closes it
# only after one and not before a digit, so "$5 and $6" stays prose. ``\[`` is
# also how ``_escape_md`` writes a literal bracket, so it needs a LaTeX command
# to count as math. Code spans are matched first because ``$`` is literal there.
_CODE_OR_MATH_RE = re.compile(
    r"(?<!\\)`[^`\n]+`"
    r"|(?P<math>"
    r"(?<!\\)\$\$(?:\\.|\$(?!\$)|[^\\$])+\$\$"
    r"|(?<![\\$])\$(?![\s$])(?:\\.|[^\\$\n])+(?<!\s)\$(?![\d$])"
    r"|(?<!\\)\\\((?:\\[^()\n]|[^\\\n])+\\\)"
    r"|(?<!\\)\\\[(?=(?:\\[^\[\]A-Za-z]|[^\\])*\\[A-Za-z])(?:\\[^\[\]]|[^\\])+\\\]"
    r")",
    re.DOTALL,
)
_MATH_BLOCK_CLOSERS = {"$$": "$$", "\\[": "\\]"}


class DocxConversionError(Exception):
    pass


def _docx_module() -> Any:
    """Import ``docx`` on demand, translating a missing dependency."""
    try:
        import docx
        import docx.oxml
        import docx.oxml.ns
        import docx.table
        import docx.text.paragraph
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise DocxConversionError(
            "Word support is unavailable because python-docx is not installed."
        ) from exc
    return docx


# --------------------------------------------------------------------------
# DOCX -> Markdown
# --------------------------------------------------------------------------


def docx_to_markdown(data: bytes, filename: str = "document.docx") -> str:
    if not data:
        raise DocxConversionError(f"{filename} is empty.")
    if data.startswith(_OLE_MAGIC):
        raise DocxConversionError(
            "Legacy .doc files are not supported yet. "
            "Please save the document as .docx and try again."
        )
    if not data.startswith(_OOXML_MAGIC):
        raise DocxConversionError(
            f"{filename} is not a valid Word document. "
            "Please open it in Word and save it as a new .docx file."
        )
    _validate_docx_archive(data, filename)
    try:
        docx = _docx_module()
        document = docx.Document(BytesIO(data))
        from deeptutor.co_writer.docx_math import prepare_native_math

        prepare_native_math(document.element.body)
        numbering = _numbering_formats(document)
        tables_seen = 0
        blocks = []
        for block in _iter_blocks(document):
            table_ordinal = None
            if type(block).__name__ == "Table":
                table_ordinal = tables_seen
                tables_seen += 1
            blocks.append(_block_to_markdown(block, numbering, table_ordinal))
        markdown = _join_blocks(blocks)
    except DocxConversionError:
        raise
    except Exception as exc:
        markdown = _plain_ooxml_fallback(data, filename, exc)
    cleaned = markdown.strip()
    if not cleaned:
        raise DocxConversionError(f"{filename} has no extractable text.")
    if len(cleaned) > _MAX_MARKDOWN_CHARS:
        raise DocxConversionError(
            f"{filename} exceeds the Co-Writer character limit "
            f"({_MAX_MARKDOWN_CHARS:,} characters)."
        )
    return cleaned


def _validate_docx_archive(data: bytes, filename: str) -> None:
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise DocxConversionError(
            f"{filename} is not a valid Word document. "
            "Please open it in Word and save it as a new .docx file."
        ) from exc
    with archive:
        members = [info for info in archive.infolist() if not info.is_dir()]
        if len(members) > _DOCX_MAX_MEMBERS:
            raise DocxConversionError(f"{filename} has too many archive members ({len(members)}).")
        total = 0
        for info in members:
            if info.file_size > _DOCX_MAX_MEMBER_BYTES:
                raise DocxConversionError(
                    f"{filename}: archive member {info.filename} is too large."
                )
            total += info.file_size
            if total > _DOCX_MAX_TOTAL_UNCOMPRESSED:
                raise DocxConversionError(f"{filename}: uncompressed contents are too large.")
            if (
                info.compress_size
                and info.file_size / info.compress_size > _DOCX_MAX_COMPRESSION_RATIO
            ):
                raise DocxConversionError(
                    f"{filename}: archive member {info.filename} "
                    "has a suspicious compression ratio."
                )


def _plain_ooxml_fallback(data: bytes, filename: str, cause: Exception) -> str:
    from deeptutor.co_writer.docx_math import prepare_fallback_math
    from deeptutor.utils.document_extractor import _extract_docx

    try:
        text = _extract_docx(data, filename, prepare_xml=prepare_fallback_math)
        # Literal Word backticks must not quote an equation as Markdown code.
        if "`" in text:
            return "\n".join(
                line.replace("`", r"\`") if r"\(\relax " in line else line
                for line in text.split("\n")
            )
        return text
    except Exception as exc:
        raise DocxConversionError(
            f"{filename} could not be read. Please open it in Word and save it as a new .docx file."
        ) from (exc or cause)


def _numbering_formats(document: Any) -> dict[tuple[str, str], str]:
    """Map ``(numId, ilvl)`` to the Word numbering format, when available."""
    docx = _docx_module()
    qn = docx.oxml.ns.qn
    try:
        numbering = document.part.numbering_part.element
    except Exception:
        return {}
    try:
        abstract: dict[str, dict[str, str]] = {}
        for node in numbering.findall(qn("w:abstractNum")):
            abstract_id = node.get(qn("w:abstractNumId"))
            if abstract_id is None:
                continue
            levels: dict[str, str] = {}
            for lvl in node.findall(qn("w:lvl")):
                ilvl = lvl.get(qn("w:ilvl")) or "0"
                fmt_node = lvl.find(qn("w:numFmt"))
                if fmt_node is not None:
                    levels[ilvl] = (fmt_node.get(qn("w:val")) or "").lower()
            abstract[abstract_id] = levels
        formats: dict[tuple[str, str], str] = {}
        for node in numbering.findall(qn("w:num")):
            num_id = node.get(qn("w:numId"))
            ref = node.find(qn("w:abstractNumId"))
            if num_id is None or ref is None:
                continue
            for ilvl, fmt in abstract.get(ref.get(qn("w:val")) or "", {}).items():
                formats[(num_id, ilvl)] = fmt
        return formats
    except Exception:
        return {}


def _iter_blocks(document: Any) -> Iterator[Any]:
    docx = _docx_module()
    qn = docx.oxml.ns.qn
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            yield docx.text.paragraph.Paragraph(child, document)
        elif child.tag == qn("w:tbl"):
            yield docx.table.Table(child, document)


def _block_to_markdown(
    block: Any,
    numbering: dict[tuple[str, str], str],
    table_ordinal: int | None = None,
) -> str:
    if type(block).__name__ == "Table":
        return _table_to_markdown(block, table_ordinal)
    return _paragraph_to_markdown(block, numbering)


def _paragraph_to_markdown(paragraph: Any, numbering: dict[tuple[str, str], str]) -> str:
    if not (paragraph.text or "").strip():
        return ""
    style_name = _style_name(paragraph)
    lower = style_name.lower()
    body = _inline_content_to_markdown(paragraph) or _escape_md(paragraph.text.strip())
    heading_level = _HEADING_STYLES.get(lower)
    if heading_level:
        return f"{'#' * heading_level} {body}"
    kind, level = _list_kind(paragraph, lower, numbering)
    indent = "  " * level
    if kind == "ol":
        return f"{indent}1. {body}"
    if kind == "ul":
        return f"{indent}- {body}"
    if lower in _QUOTE_STYLES:
        return f"> {body}"
    return body


def _style_name(paragraph: Any) -> str:
    try:
        if paragraph.style is not None and paragraph.style.name:
            return str(paragraph.style.name)
    except Exception:
        pass
    return ""


def _list_kind(
    paragraph: Any, lower_style: str, numbering: dict[tuple[str, str], str]
) -> tuple[str | None, int]:
    """Return ``(kind, indent_level)`` where kind is ``ul``, ``ol`` or ``None``."""
    if "heading" in lower_style or lower_style in {"title", "subtitle"}:
        return None, 0
    num_id, ilvl = _numbering_ref(paragraph)
    level = int(ilvl) if ilvl and ilvl.isdecimal() else 0
    level = min(level, 5)
    if num_id is not None:
        fmt = numbering.get((num_id, ilvl or "0"), "")
        if fmt == "bullet":
            return "ul", level
        if fmt in _ORDERED_NUM_FMTS:
            return "ol", level
    # Fall back to the style name when numbering.xml is absent or unreadable.
    if "number" in lower_style or "enum" in lower_style:
        return "ol", level
    if "bullet" in lower_style:
        return "ul", level
    if num_id is not None:
        return "ul", level
    return None, 0


def _numbering_ref(paragraph: Any) -> tuple[str | None, str | None]:
    docx = _docx_module()
    qn = docx.oxml.ns.qn
    try:
        p_pr = paragraph._p.pPr
        if p_pr is None or p_pr.numPr is None:
            return None, None
        num_pr = p_pr.numPr
        num_id_node = num_pr.find(qn("w:numId"))
        ilvl_node = num_pr.find(qn("w:ilvl"))
        num_id = num_id_node.get(qn("w:val")) if num_id_node is not None else None
        ilvl = ilvl_node.get(qn("w:val")) if ilvl_node is not None else "0"
        return num_id, ilvl
    except Exception:
        return None, None


def _inline_content_to_markdown(paragraph: Any) -> str:
    """Render runs *and* hyperlinks; ``paragraph.runs`` omits linked runs."""
    parts: list[str] = []
    try:
        items = list(paragraph.iter_inner_content())
    except Exception:
        items = list(paragraph.runs)
    for item in items:
        if type(item).__name__ == "Hyperlink":
            text = _runs_to_markdown(getattr(item, "runs", [])) or _escape_md(item.text or "")
            if not text:
                continue
            address = (getattr(item, "address", "") or "").strip()
            parts.append(f"[{text}]({address})" if address else text)
        else:
            parts.append(_run_to_markdown(item))
    return "".join(parts)


def _runs_to_markdown(runs: Any) -> str:
    return "".join(_run_to_markdown(run) for run in runs)


def _run_to_markdown(run: Any) -> str:
    text = run.text or ""
    if not text:
        return ""
    try:
        font_name = (run.font.name or "").lower()
    except Exception:
        font_name = ""
    if font_name in _CODE_FONTS:
        return f"`{text}`" if "`" not in text else _escape_md(text)
    escaped = _escape_md(text)
    # Markers wrap only the non-space core: CommonMark won't close ``**`` after
    # a space, so Word's ``"Hello "`` bold run must become ``**Hello** ``.
    out = escaped.strip()
    if not out:
        return escaped
    lead = escaped[: len(escaped) - len(escaped.lstrip())]
    trail = escaped[len(escaped.rstrip()) :]
    try:
        if run.font.strike:
            out = f"~~{out}~~"
    except Exception:
        pass
    if run.bold and run.italic:
        out = f"***{out}***"
    elif run.bold:
        out = f"**{out}**"
    elif run.italic:
        out = f"*{out}*"
    return f"{lead}{out}{trail}"


def _table_to_markdown(table: Any, table_ordinal: int | None = None) -> str:
    rows: list[list[str]] = []
    for row_index, row in enumerate(table.rows):
        try:
            cells = [_cell_text(cell) for cell in row.cells]
        except Exception as exc:
            where = f"row #{row_index + 1}"
            if table_ordinal is not None:
                where = f"table #{table_ordinal + 1} {where}"
            logger.warning(
                "DOCX %s could not be parsed; kept a placeholder row (%s)",
                where,
                exc,
            )
            rows.append([_UNPARSEABLE_ROW_CELL])
            continue
        if any(cell.strip() for cell in cells):
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    normalized = [row + [""] * (width - len(row)) for row in rows]
    header = normalized[0]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    for row in normalized[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _cell_text(cell: Any) -> str:
    text = " ".join(part.strip() for part in (cell.text or "").splitlines() if part.strip())

    # Before a pipe, n literal backslashes need 2n + 1 backslashes even
    # inside math, otherwise the table parser sees a column separator.
    def escape_math(formula: str) -> str:
        return re.sub(r"\\+(?=\|)", lambda m: m[0] * 2, formula)

    return _map_outside_math(text, lambda part: part.replace("\\", "\\\\"), escape_math).replace(
        "|", "\\|"
    )


def _join_blocks(blocks: list[str]) -> str:
    return "\n\n".join(_group_code_blocks(blocks))


def _group_code_blocks(blocks: list[str]) -> list[str]:
    """Re-fence runs of monospaced paragraphs that were a code block.

    A single monospaced paragraph stays inline code; two or more in a row are
    far more likely to be a fenced block that ``markdown_to_docx`` flattened.
    """
    out: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if not run:
            return
        if len(run) == 1:
            out.append(run[0])
        else:
            out.append("```\n" + "\n".join(line[1:-1] for line in run) + "\n```")
        run.clear()

    for block in blocks:
        if not block.strip():
            continue
        if _is_code_line(block):
            run.append(block)
            continue
        flush()
        out.append(block)
    flush()
    return out


def _is_code_line(block: str) -> bool:
    return (
        len(block) >= 2
        and block.startswith("`")
        and block.endswith("`")
        and "`" not in block[1:-1]
        and "\n" not in block
    )


def _escape_md(text: str) -> str:
    return _map_outside_math(text, lambda part: _ESCAPE_RE.sub(r"\\\1", part))


def _map_outside_math(
    text: str, convert: Callable[[str], str], convert_math: Callable[[str], str] | None = None
) -> str:
    """Apply ``convert`` to ``text`` preserving LaTeX unless separately mapped."""
    out: list[str] = []
    cursor = 0
    for start, formula in _math_spans(text).items():
        out.append(convert(text[cursor:start]))
        out.append(convert_math(formula) if convert_math else formula)
        cursor = start + len(formula)
    out.append(convert(text[cursor:]))
    return "".join(out)


def _math_spans(text: str) -> dict[int, str]:
    """Map the offset of each LaTeX formula in ``text`` to its source."""
    return {
        match.start(): match["math"] for match in _CODE_OR_MATH_RE.finditer(text) if match["math"]
    }


# --------------------------------------------------------------------------
# Markdown -> DOCX
# --------------------------------------------------------------------------


def markdown_to_docx(content: str, title: str = "") -> bytes:
    del title  # any heading already lives in the markdown body
    docx = _docx_module()
    document = docx.Document()
    content = _XML_INVALID_TEXT.sub("", content or "")
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    numbers = _ListNumbers(document)
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            index += 1
            continue
        indent = _leading_indent(line)
        fence = _MD_FENCE_RE.match(stripped)
        if fence:
            numbers.close(indent)
            index = _append_code_block(document, lines, index, fence.end())
            continue
        math_block = _math_block(lines, index)
        if math_block:
            numbers.close(indent)
            document.add_paragraph().add_run("\n".join(math_block).strip())
            index += len(math_block)
            continue
        if (
            stripped.startswith("|")
            and index + 1 < len(lines)
            and _MD_TABLE_SEP_RE.match(lines[index + 1].strip())
        ):
            numbers.close(indent)
            index = _append_markdown_table(document, lines, index)
            continue
        heading = _MD_HEADING_RE.match(stripped)
        if heading:
            numbers.close(indent)
            level = min(len(heading.group(1)), 6)
            text = heading.group(2).strip()
            if text:
                _append_styled_paragraph(document, text, f"Heading {level}", heading_level=level)
            index += 1
            continue
        if _MD_HR_RE.match(stripped):
            numbers.close(indent)
            index += 1
            continue
        quote = _MD_QUOTE_RE.match(stripped)
        if quote:
            numbers.close(indent)
            _append_styled_paragraph(document, quote.group(1), "Quote")
            index += 1
            continue
        unordered = _MD_UL_RE.match(stripped)
        if unordered:
            numbers.close(indent)
            _append_styled_paragraph(
                document, unordered.group(1), _list_style("List Bullet", indent)
            )
            index += 1
            continue
        ordered = _MD_OL_RE.match(stripped)
        if ordered:
            paragraph = _append_styled_paragraph(
                document, ordered.group(2), _list_style("List Number", indent)
            )
            numbers.apply(paragraph, indent, int(ordered.group(1)))
            index += 1
            continue
        # Text right below an item still belongs to it, even without an indent.
        if index and not lines[index - 1].strip():
            numbers.close(indent)
        paragraph = document.add_paragraph()
        _add_inline_runs(paragraph, stripped)
        index += 1
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


class _ListNumbers:
    """Give each ordered list the numbers of its Markdown source.

    The items of a Word list style share one counter in the whole document. When
    a style is used for another list than before, that list gets a numbering
    definition of its own, which sets the counter to the right number.
    """

    def __init__(self, document: Any) -> None:
        self._document = document
        # Open lists from the outside in, as ``[indent, number of the last item]``.
        self._open: list[list[int]] = []
        # Style name -> the list that used it last, and its numbering id.
        self._current: dict[str, tuple[list[int], int]] = {}
        self._last_num: Any = None

    def close(self, indent: int) -> None:
        """End the lists that a block at ``indent`` is not nested in."""
        while self._open and self._open[-1][0] >= indent:
            self._open.pop()

    def apply(self, paragraph: Any, indent: int, number: int) -> None:
        """Number ``paragraph`` as the next item of the list at ``indent``."""
        self.close(indent + 1)
        if not self._open or self._open[-1][0] != indent:
            self._open.append([indent, number - 1])
        item_list = self._open[-1]
        item_list[1] += 1
        style = _style_name(paragraph)
        current, num_id = self._current.get(style, (None, 0))
        if current is not item_list:
            new_id = self._define(paragraph.style, item_list[1])
            if new_id is None:
                return
            num_id = new_id
            self._current[style] = (item_list, num_id)
        num_pr = paragraph._p.get_or_add_pPr().get_or_add_numPr()
        num_pr.get_or_add_ilvl().val = 0
        num_pr.get_or_add_numId().val = num_id

    def _define(self, style: Any, start: int) -> int | None:
        """Add a numbering definition that shows ``style`` from ``start``."""
        p_pr = style.element.pPr
        if p_pr is None or p_pr.numPr is None or p_pr.numPr.numId is None:
            return None
        numbering = self._document.part.numbering_part.element
        base = numbering.num_having_numId(p_pr.numPr.numId.val)
        if self._last_num is None:
            num = numbering.add_num(base.abstractNumId.val)
        else:
            # ``add_num`` scans all ids for a free one, slow with many lists.
            num = type(base).new(self._last_num.numId + 1, base.abstractNumId.val)
            self._last_num.addnext(num)
        self._last_num = num
        num.add_lvlOverride(ilvl=0).add_startOverride(start)
        return int(num.numId)


def _leading_indent(line: str) -> int:
    expanded = line.replace("\t", "    ")
    return (len(expanded) - len(expanded.lstrip(" "))) // 2


def _list_style(base: str, indent: int) -> str:
    # Word has three levels of these styles.
    return base if indent <= 0 else f"{base} {min(indent, 2) + 1}"


def _append_styled_paragraph(
    document: Any, text: str, style: str, *, heading_level: int | None = None
) -> Any:
    try:
        paragraph = document.add_paragraph(style=style)
    except (KeyError, ValueError):
        if heading_level is not None:
            paragraph = document.add_heading("", level=heading_level)
        else:
            paragraph = document.add_paragraph()
    _add_inline_runs(paragraph, text)
    return paragraph


def _append_code_block(document: Any, lines: list[str], index: int, fence_length: int) -> int:
    index += 1
    collected: list[str] = []
    while index < len(lines):
        # Shorter fences and lines with info strings are literal code.
        closing = _MD_FENCE_RE.fullmatch(lines[index].strip())
        if closing and closing.end() >= fence_length:
            index += 1
            break
        collected.append(lines[index])
        index += 1
    for line in collected or [""]:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(line)
        run.font.name = _CODE_FONT
    return index


def _math_block(lines: list[str], index: int) -> list[str]:
    r"""Lines of the display formula opened at ``index`` and closed on a later line.

    They stay in one paragraph: on their own, ``- x`` would become a bullet and
    ``\\`` an escape. A blank line or another opening delimiter first means the
    formula is not closed.
    """
    opening = lines[index].strip()
    closer = _MATH_BLOCK_CLOSERS.get(opening[:2])
    if closer is None or closer in opening[2:]:
        return []
    for end in range(index + 1, len(lines)):
        if closer in lines[end]:
            block = [line.rstrip() for line in lines[index : end + 1]]
            text = "\n".join(block).strip()
            return block if _math_spans(text).get(0) == text else []
        stripped = lines[end].strip()
        if not stripped or stripped.startswith(opening[:2]):
            break
    return []


def _append_markdown_table(document: Any, lines: list[str], index: int) -> int:
    rows: list[list[str]] = [_split_table_row(lines[index])]
    index += 2
    while index < len(lines) and lines[index].strip().startswith("|"):
        rows.append(_split_table_row(lines[index]))
        index += 1
    cols = max((len(row) for row in rows), default=0)
    if cols == 0:
        return index
    table = document.add_table(rows=len(rows), cols=cols)
    try:
        table.style = "Table Grid"
    except (KeyError, ValueError):
        pass
    for r_idx, row in enumerate(rows):
        for c_idx in range(cols):
            table.rows[r_idx].cells[c_idx].text = row[c_idx] if c_idx < len(row) else ""
    return index


def _split_table_row(line: str) -> list[str]:
    r"""Split on unescaped ``|`` so that ``\|`` stays inside a cell."""
    stripped = line.strip()
    cells: list[str] = []
    start = 0
    for match in _UNESCAPED_PIPE_RE.finditer(stripped):
        pos = match.end() - 1
        cells.append(stripped[start:pos])
        start = pos + 1
    cells.append(stripped[start:])
    if cells and not cells[0].strip():
        cells.pop(0)
    if cells and not cells[-1].strip():
        cells.pop()
    return [_map_outside_math(cell.strip(), _unescape_md, _unescape_math_pipes) for cell in cells]


def _unescape_math_pipes(formula: str) -> str:
    return re.sub(r"(\\+)\|", lambda m: "\\" * (len(m[1]) // 2) + "|", formula)


def _unescape_md(text: str) -> str:
    masked, saved = _mask_escapes(text)
    # Notes serialize in-cell line breaks as <br>. Keep code examples literal.
    masked = re.sub(
        r"`[^`\n]+`|<br\s*/?>",
        lambda match: match[0] if match[0].startswith("`") else "\n",
        masked,
        flags=re.IGNORECASE,
    )
    return _unmask(masked, saved)


def _mask_escapes(text: str) -> tuple[str, deque[str]]:
    r"""Replace ``\X`` escapes and formulas with a sentinel so markers cannot match them."""
    formulas = _math_spans(text)
    out: list[str] = []
    saved: deque[str] = deque()
    i = 0
    while i < len(text):
        if i in formulas:
            saved.append(formulas[i])
            out.append(_MASK)
            i += len(formulas[i])
        elif text[i] == "\\" and i + 1 < len(text) and text[i + 1] in _ESCAPABLE:
            saved.append(text[i + 1])
            out.append(_MASK)
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out), saved


def _unmask(fragment: str, saved: deque[str]) -> str:
    if _MASK not in fragment:
        return fragment
    return "".join(saved.popleft() if ch == _MASK else ch for ch in fragment)


def _add_inline_runs(paragraph: Any, text: str) -> None:
    # A literal NUL in the input collides with the escape sentinel ``_MASK``
    # and would make ``_unmask`` pop a saved char that was never stored. NUL is
    # not valid XML text content anyway, so drop it before masking.
    text = _XML_INVALID_TEXT.sub("", text)
    masked, saved = _mask_escapes(text)
    cursor = 0
    for match in _INLINE_RE.finditer(masked):
        if match.start() > cursor:
            paragraph.add_run(_unmask(masked[cursor : match.start()], saved))
        groups = match.groupdict()
        if groups["link_text"] is not None:
            _add_hyperlink(
                paragraph,
                _unmask(groups["link_text"], saved),
                _unmask(groups["link_href"] or "", saved),
            )
        elif groups["code"] is not None:
            run = paragraph.add_run(_unmask(groups["code"], saved))
            run.font.name = _CODE_FONT
        elif groups["bi"] is not None:
            run = paragraph.add_run(_unmask(groups["bi"], saved))
            run.bold = True
            run.italic = True
        elif groups["b1"] is not None or groups["b2"] is not None:
            run = paragraph.add_run(_unmask(groups["b1"] or groups["b2"] or "", saved))
            run.bold = True
        elif groups["strike"] is not None:
            run = paragraph.add_run(_unmask(groups["strike"], saved))
            run.font.strike = True
        else:
            run = paragraph.add_run(_unmask(groups["i1"] or groups["i2"] or "", saved))
            run.italic = True
        cursor = match.end()
    if cursor < len(masked):
        paragraph.add_run(_unmask(masked[cursor:], saved))


def _add_hyperlink(paragraph: Any, text: str, url: str) -> None:
    if not text:
        return
    if not url:
        paragraph.add_run(text)
        return
    docx = _docx_module()
    qn = docx.oxml.ns.qn
    try:
        r_id = paragraph.part.relate_to(url, _HYPERLINK_REL, is_external=True)
        link = docx.oxml.OxmlElement("w:hyperlink")
        link.set(qn("r:id"), r_id)
        run = docx.oxml.OxmlElement("w:r")
        r_pr = docx.oxml.OxmlElement("w:rPr")
        style = docx.oxml.OxmlElement("w:rStyle")
        style.set(qn("w:val"), "Hyperlink")
        r_pr.append(style)
        run.append(r_pr)
        node = docx.oxml.OxmlElement("w:t")
        node.text = text
        node.set(_XML_SPACE, "preserve")
        run.append(node)
        link.append(run)
        paragraph._p.append(link)
    except Exception:
        paragraph.add_run(text)


__all__ = [
    "DocxConversionError",
    "docx_to_markdown",
    "markdown_to_docx",
]
