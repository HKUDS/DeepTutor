"""Mermaid ``mindmap`` sanitization and validation grounded in Mermaid's grammar.

Mermaid's ``mindmap`` grammar (``mindmap.jison`` + ``MindmapDB``) does not
support flowchart styling directives (``classDef``, ``class``, ``style``,
``linkStyle``) or inline ``:::class`` suffixes on shaped nodes, yet treats any
indented plain line under the root as a normal node label.

To fix broken LLM-generated mindmaps without silently discarding valid AST
nodes (including educational CSS/Mermaid examples such as
``style Node color: red`` or ``classDef CSS fill:red``), sanitization follows
two strict rules:

1. Hard Mermaid errors are always detected and repaired: inline ``:::class``
   suffixes on shaped nodes, non-child (``indent <= root_indent`` or pre-root)
   flowchart styling directives, and indented flowchart directives that fail
   Mermaid's node lexer (e.g. ``rgba(...),stroke:...``).
2. Parser-valid indented labels and native standalone ``:::class`` / ``::icon``
   decorators are preserved unless explicitly cross-referenced by a confirmed
   hard flowchart styling error in the same diagram.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal

_MINDMAP_HEADER_RE = re.compile(r"^mindmap(?:\s*%%.*)?$")
_MINDMAP_FRONTMATTER_FENCE_RE = re.compile(r"^---[ \t]*$")
_MINDMAP_KEYWORD_PREFIX_RE = re.compile(r"^mindmap\b", re.IGNORECASE)
_MINDMAP_CLASSDEF_CSS_RE = re.compile(
    r"^\s*classDef\s+(?P<classes>[\w-]+(?:\s*,\s*[\w-]+)*)\s+(?P<spec>.+)$",
    re.IGNORECASE,
)
_MINDMAP_CLASSDEF_EMPTY_SEMI_RE = re.compile(
    r"^\s*classDef\s+(?P<classes>[\w-]+(?:\s*,\s*[\w-]+)*)\s*;(?:\s*%%.*)?\s*$",
    re.IGNORECASE,
)
_MINDMAP_LINKSTYLE_RE = re.compile(
    r"^\s*linkStyle\s+(?P<target>default|\d+(?:\s*,\s*\d+)*)\s+(?P<rest>.+)$",
    re.IGNORECASE,
)
_MINDMAP_LINKSTYLE_INTERPOLATE_RE = re.compile(
    r"^interpolate\s+[A-Za-z][\w-]*(?:\s*,?\s*(?P<spec>.+))?$",
    re.IGNORECASE,
)
_MINDMAP_STYLE_RE = re.compile(r"^\s*style\s+(?P<nodes>[\w-]+(?:\s*,\s*[\w-]+)*)\s+(?P<spec>.+)$")
_MINDMAP_CLASS_ASSIGN_RE = re.compile(
    r"^\s*class\s+(?P<nodes>[\w-]+(?:\s*,\s*[\w-]+)*)\s+"
    r"(?P<classes>[\w-]+(?:\s*,\s*[\w-]+)*)"
    r"(?P<semi>\s*;)?(?:\s*%%.*)?\s*$"
)
_MINDMAP_TRAILING_INLINE_CLASS_RE = re.compile(
    r"^\s*(?P<classes>:::[\w-]+(?:(?:[ \t]+|\s*,\s*)[\w-]+)*"
    r"(?:\s*:::[\w-]+(?:(?:[ \t]+|\s*,\s*)[\w-]+)*)*)"
    r"(?P<semi>\s*;)?(?P<comment>[ \t]*%%.*)?\s*$"
)
# Plain (unshaped) mindmap lines only strip ``:::class`` when attached directly
# to a non-whitespace token (e.g. ``Plain label:::highlight``), never prose
# mentioning a class token after whitespace (e.g. ``How to apply :::highlight``).
_MINDMAP_PLAIN_INLINE_CLASS_RE = re.compile(
    r"^(?P<prefix>\S.*\S|\S)"
    r"(?P<classes>(?:(?<!:):::[\w-]+(?:(?:[ \t]+|\s*,\s*)[\w-]+)*)+)"
    r"(?P<semi>\s*;)?\s*$"
)
_MINDMAP_NODE_ID_TOKEN_RE = re.compile(r"^[\w-]+$")
_MINDMAP_DSTART_TOKENS = ("(-", "))", "((", "{{", "(", "[", ")")
_MINDMAP_DEND_TOKENS = ("))", ")", "]", "}}", "(-", "-)", "((", "(")
_MINDMAP_DELIMITER_CHARS = frozenset("([){}")
_MINDMAP_UNQUOTED_STOP_CHARS = frozenset(")](}")
_CSS_FORBIDDEN_VALUE_CHARS = frozenset("[]{}")
_CSS_DECL_RE = re.compile(r"^(?P<prop>--[A-Za-z0-9_-]+|[A-Za-z][A-Za-z-]*)\s*:\s*(?P<val>.+)$")
_CSS_IMPORTANT_SUFFIX_RE = re.compile(r"\s*!important\s*$", re.IGNORECASE)
_CSS_FONT_FAMILY_CONT_RE = re.compile(r"""^['"]?[A-Za-z][\w\s-]*['"]?$""")
_CSS_DASHARRAY_CONT_RE = re.compile(r"^\d+(?:\.\d+)?(?:px|%|em|rem)?$", re.IGNORECASE)
_CSS_MULTIWORD_KEYWORD_PROPS = frozenset(
    {
        "background",
        "border",
        "border-bottom",
        "border-left",
        "border-right",
        "border-style",
        "border-top",
        "outline",
        "outline-style",
        "paint-order",
        "text-decoration",
        "transition",
    }
)
_CSS_VALUE_KEYWORDS = frozenset(
    {
        # Line / border / decoration keywords
        "all",
        "auto",
        "blink",
        "bold",
        "bolder",
        "currentcolor",
        "dashed",
        "dotted",
        "double",
        "ease",
        "ease-in",
        "ease-in-out",
        "ease-out",
        "fill",
        "groove",
        "hidden",
        "inherit",
        "initial",
        "inset",
        "italic",
        "lighter",
        "line-through",
        "linear",
        "markers",
        "medium",
        "none",
        "normal",
        "oblique",
        "outset",
        "overline",
        "ridge",
        "solid",
        "stroke",
        "thick",
        "thin",
        "transparent",
        "underline",
        "unset",
        "wavy",
        # Standard W3C CSS Color Module Level 4 named colors
        "aliceblue",
        "antiquewhite",
        "aqua",
        "aquamarine",
        "azure",
        "beige",
        "bisque",
        "black",
        "blanchedalmond",
        "blue",
        "blueviolet",
        "brown",
        "burlywood",
        "cadetblue",
        "chartreuse",
        "chocolate",
        "coral",
        "cornflowerblue",
        "cornsilk",
        "crimson",
        "cyan",
        "darkblue",
        "darkcyan",
        "darkgoldenrod",
        "darkgray",
        "darkgreen",
        "darkgrey",
        "darkkhaki",
        "darkmagenta",
        "darkolivegreen",
        "darkorange",
        "darkorchid",
        "darkred",
        "darksalmon",
        "darkseagreen",
        "darkslateblue",
        "darkslategray",
        "darkslategrey",
        "darkturquoise",
        "darkviolet",
        "deeppink",
        "deepskyblue",
        "dimgray",
        "dimgrey",
        "dodgerblue",
        "firebrick",
        "floralwhite",
        "forestgreen",
        "fuchsia",
        "gainsboro",
        "ghostwhite",
        "gold",
        "goldenrod",
        "gray",
        "green",
        "greenyellow",
        "grey",
        "honeydew",
        "hotpink",
        "indianred",
        "indigo",
        "ivory",
        "khaki",
        "lavender",
        "lavenderblush",
        "lawngreen",
        "lemonchiffon",
        "lightblue",
        "lightcoral",
        "lightcyan",
        "lightgoldenrodyellow",
        "lightgray",
        "lightgreen",
        "lightgrey",
        "lightpink",
        "lightsalmon",
        "lightseagreen",
        "lightskyblue",
        "lightslategray",
        "lightslategrey",
        "lightsteelblue",
        "lightyellow",
        "lime",
        "limegreen",
        "linen",
        "magenta",
        "maroon",
        "mediumaquamarine",
        "mediumblue",
        "mediumorchid",
        "mediumpurple",
        "mediumseagreen",
        "mediumslateblue",
        "mediumspringgreen",
        "mediumturquoise",
        "mediumvioletred",
        "midnightblue",
        "mintcream",
        "mistyrose",
        "moccasin",
        "navajowhite",
        "navy",
        "oldlace",
        "olive",
        "olivedrab",
        "orange",
        "orangered",
        "orchid",
        "palegoldenrod",
        "palegreen",
        "paleturquoise",
        "palevioletred",
        "papayawhip",
        "peachpuff",
        "peru",
        "pink",
        "plum",
        "powderblue",
        "purple",
        "rebeccapurple",
        "red",
        "rosybrown",
        "royalblue",
        "saddlebrown",
        "salmon",
        "sandybrown",
        "seagreen",
        "seashell",
        "sienna",
        "silver",
        "skyblue",
        "slateblue",
        "slategray",
        "slategrey",
        "snow",
        "springgreen",
        "steelblue",
        "tan",
        "teal",
        "thistle",
        "tomato",
        "turquoise",
        "violet",
        "wheat",
        "white",
        "whitesmoke",
        "yellow",
        "yellowgreen",
    }
)
_MERMAID_CSS_PROPERTIES = frozenset(
    {
        "alignment-baseline",
        "backdrop-filter",
        "background",
        "background-color",
        "border",
        "border-bottom",
        "border-color",
        "border-left",
        "border-radius",
        "border-right",
        "border-style",
        "border-top",
        "border-width",
        "box-shadow",
        "color",
        "cursor",
        "display",
        "dominant-baseline",
        "fill",
        "fill-opacity",
        "fill-rule",
        "filter",
        "font",
        "font-family",
        "font-size",
        "font-style",
        "font-variant",
        "font-weight",
        "height",
        "letter-spacing",
        "line-height",
        "margin",
        "margin-bottom",
        "margin-left",
        "margin-right",
        "margin-top",
        "marker-end",
        "marker-start",
        "max-height",
        "max-width",
        "min-height",
        "min-width",
        "opacity",
        "outline",
        "outline-color",
        "outline-style",
        "outline-width",
        "overflow",
        "padding",
        "padding-bottom",
        "padding-left",
        "padding-right",
        "padding-top",
        "paint-order",
        "pointer-events",
        "rx",
        "ry",
        "shape-rendering",
        "stroke",
        "stroke-dasharray",
        "stroke-dashoffset",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-miterlimit",
        "stroke-opacity",
        "stroke-width",
        "text-align",
        "text-anchor",
        "text-decoration",
        "text-rendering",
        "text-shadow",
        "text-transform",
        "transform",
        "transition",
        "user-select",
        "vector-effect",
        "visibility",
        "white-space",
        "width",
        "word-break",
        "word-wrap",
        "z-index",
    }
)
MINDMAP_FLOWCHART_SYNTAX_ERROR = (
    "Mermaid mindmap does not support flowchart styling directives "
    "(classDef, class, style, linkStyle) or inline :::class annotations."
)
_MINDMAP_HEADER_BLANK_LINE_ERROR = (
    "Mermaid mindmap header must not have trailing whitespace or a blank line before the root node."
)
_MINDMAP_INLINE_COMMENT_BLANK_LINE_ERROR = (
    "Mermaid mindmap node or icon with an inline %% comment must not be followed by a blank line."
)
_MINDMAP_NODE_SYNTAX_ERROR = "Mermaid mindmap contains invalid node delimiter or syntax."


@dataclass(frozen=True, slots=True)
class _MindmapLexScan:
    multiline_continuations: set[int]
    multiline_groups: dict[int, list[int]]
    shaped_node_ids: set[str]
    shaped_inline_class: dict[int, tuple[str, list[str]]]
    inline_comment_lines: set[int]
    syntax_error_lines: set[int]


@dataclass(frozen=True, slots=True)
class _MindmapBodyAnalysis:
    root_idx: int | None
    root_indent: int | None
    multiline_continuations: set[int]
    directive_indices: set[int]
    orphan_decorator_indices: set[int]
    shaped_inline_class: dict[int, tuple[str, list[str]]]
    inline_comment_lines: set[int]
    confirmed_classes: set[str]
    syntax_error_lines: set[int]


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip())


def _is_mermaid_comment_line(line: str) -> bool:
    """Return True for lines stripped by Mermaid's ``cleanupComments`` preprocessor.

    Mirrors ``/^\\s*%%(?!{)[^\\n]+\\n?/gm`` from Mermaid's ``src/diagram-api/comments.ts``.
    """
    stripped = line.lstrip()
    return stripped.startswith("%%") and not stripped.startswith("%%{") and len(stripped) > 2


def _is_mindmap_decorator(stripped: str) -> bool:
    """Return True for Mermaid's native standalone ``::icon(...)`` or ``:::`` lines."""
    return stripped.startswith(":::") or stripped.lower().startswith("::icon(")


def find_frontmatter_end_index(lines: list[str], start_idx: int = 0) -> int | None:
    """Return the line index immediately after a valid YAML frontmatter block, or ``None``.

    Mirrors Mermaid's ``frontMatterRegex``: both opening and closing ``---``
    fences must be un-indented and enclose at least one line.
    """
    total = len(lines)
    if start_idx >= total or not _MINDMAP_FRONTMATTER_FENCE_RE.fullmatch(lines[start_idx]):
        return None
    for candidate in range(start_idx + 2, total):
        if _MINDMAP_FRONTMATTER_FENCE_RE.fullmatch(lines[candidate]):
            return candidate + 1
    return None


def find_mindmap_header_index(lines: list[str], *, allow_preamble: bool = True) -> int | None:
    """Return the index of the leading ``mindmap`` keyword line, or ``None``.

    Skips leading blank lines, ``%%`` comments, and single- or multi-line
    ``%%{...}%%`` directives. When *allow_preamble* is True, leading YAML
    frontmatter (un-indented ``---`` ... ``---``) is also skipped.
    """
    idx = 0
    total = len(lines)
    while idx < total and not lines[idx].strip():
        idx += 1
    if allow_preamble and idx < total and _MINDMAP_FRONTMATTER_FENCE_RE.fullmatch(lines[idx]):
        after_fm = find_frontmatter_end_index(lines, idx)
        if after_fm is None:
            return None
        idx = after_fm
    while idx < total:
        stripped = lines[idx].strip()
        if not stripped:
            idx += 1
            continue
        if stripped.startswith("%%{"):
            if "}%%" in stripped[3:]:
                idx += 1
                continue
            closed = False
            for candidate in range(idx + 1, total):
                if "}%%" in lines[candidate]:
                    idx = candidate + 1
                    closed = True
                    break
            if not closed:
                return None
            continue
        if stripped.startswith("%%"):
            idx += 1
            continue
        return idx if _MINDMAP_HEADER_RE.fullmatch(stripped) else None
    return None


def _match_mindmap_dend(line: str, pos: int) -> int | None:
    """Return the end index of a Mermaid mindmap ``NODE_DEND`` token at *pos*."""
    for token in _MINDMAP_DEND_TOKENS:
        if line.startswith(token, pos):
            return pos + len(token)
    return None


def _match_mindmap_dstart(line: str, pos: int, *, at_content_start: bool) -> int | None:
    """Return the end index of a Mermaid mindmap ``NODE_DSTART`` token at *pos*."""
    if at_content_start and line.startswith("-)", pos):
        return pos + 2
    for token in _MINDMAP_DSTART_TOKENS:
        if line.startswith(token, pos):
            return pos + len(token)
    return None


def _extract_inline_class_tokens(classes_segment: str) -> list[str]:
    """Extract individual class identifiers from a trailing ``:::a:::b,c`` tail."""
    tokens: list[str] = []
    for chunk in classes_segment.split(":::"):
        chunk = chunk.strip()
        if not chunk:
            continue
        for token in re.split(r"[\s,]+", chunk):
            if token:
                tokens.append(token)
    return tokens


def _record_shaped_trailing(
    line_idx: int,
    line: str,
    end_col: int,
    *,
    shaped_inline_class: dict[int, tuple[str, list[str]]],
    inline_comment_lines: set[int],
    syntax_error_lines: set[int],
) -> None:
    """Classify text following a shaped mindmap node's closing delimiter."""
    trailing = line[end_col:]
    if not trailing.strip():
        return
    if trailing.lstrip().startswith("%%"):
        inline_comment_lines.add(line_idx)
        return
    inline_match = _MINDMAP_TRAILING_INLINE_CLASS_RE.match(trailing)
    if inline_match:
        tokens = _extract_inline_class_tokens(inline_match.group("classes"))
        if tokens:
            comment = inline_match.group("comment") or ""
            if comment:
                inline_comment_lines.add(line_idx)
            shaped_inline_class[line_idx] = (f"{line[:end_col]}{comment}", tokens)
            return
    syntax_error_lines.add(line_idx)


def _find_unquoted_stop(line: str, start: int) -> int:
    for pos in range(start, len(line)):
        if line[pos] in _MINDMAP_UNQUOTED_STOP_CHARS:
            return pos
    return -1


def _has_unquoted_stop_ahead(lines: list[str], start_idx: int) -> bool:
    return any(
        not _is_mermaid_comment_line(later)
        and any(ch in _MINDMAP_UNQUOTED_STOP_CHARS for ch in later)
        for later in lines[start_idx:]
    )


def _has_substring_ahead(lines: list[str], start_idx: int, needle: str) -> bool:
    return any(
        not _is_mermaid_comment_line(later) and needle in later for later in lines[start_idx:]
    )


def _record_icon_trailing(
    line_idx: int,
    trailing: str,
    *,
    inline_comment_lines: set[int],
    syntax_error_lines: set[int],
) -> None:
    """Classify text following the closing ``)`` of a ``::icon(...)`` decorator."""
    if not trailing.strip():
        return
    if trailing.lstrip().startswith("%%"):
        inline_comment_lines.add(line_idx)
        return
    syntax_error_lines.add(line_idx)


def _scan_mindmap_lines(lines: list[str], header_idx: int) -> _MindmapLexScan:
    """Mirror Mermaid's ``mindmap.jison`` lexer for shaped and multiline nodes.

    Mermaid's mindmap lexer treats ``NODE_ID`` as ``[^(\\[\\n){}]+`` and enters
    ``NODE`` state on a delimiter token (``(-``, ``-)``, ``))``, ``)``, ``((``,
    ``{{``, ``(``, ``[``). Inside ``NODE``, both quoted (``"..."`` / ``"`...`"``)
    and unquoted (``[^)\\](}]+``) descriptions may span multiple lines (as may
    ``::icon(...)`` decorators), while Mermaid's ``cleanupComments`` strips
    full-line ``%%`` comments before lexing. Once ``NODE_DEND`` returns to
    ``INITIAL``, any non-comment trailing token (such as ``:::class`` or
    ``,stroke:#333`` after ``rgba(...)``) is a hard Mermaid parse error.
    """
    multiline_continuations: set[int] = set()
    multiline_groups: dict[int, list[int]] = {}
    shaped_node_ids: set[str] = set()
    shaped_inline_class: dict[int, tuple[str, list[str]]] = {}
    inline_comment_lines: set[int] = set()
    syntax_error_lines: set[int] = set()
    open_mode: Literal["quote", "md_quote", "unquoted", "icon", "directive"] | None = None
    open_start_idx = -1

    for idx in range(header_idx + 1, len(lines)):
        line = lines[idx]
        if open_mode is not None:
            multiline_continuations.add(idx)
            multiline_groups.setdefault(open_start_idx, []).append(idx)
            if open_mode == "directive":
                if "}%%" in line:
                    open_mode = None
                continue
            if _is_mermaid_comment_line(line):
                # Mermaid's ``cleanupComments`` strips full-line ``%%`` comments
                # before the mindmap lexer sees multiline strings or icons.
                continue
            if open_mode == "icon":
                close_paren = line.find(")")
                if close_paren == -1:
                    continue
                open_mode = None
                _record_icon_trailing(
                    idx,
                    line[close_paren + 1 :],
                    inline_comment_lines=inline_comment_lines,
                    syntax_error_lines=syntax_error_lines,
                )
                continue
            if open_mode in ("quote", "md_quote"):
                quote_delim = '`"' if open_mode == "md_quote" else '"'
                close_pos = line.find(quote_delim)
                if close_pos == -1:
                    if open_mode == "md_quote" and any(ch in ("`", '"') for ch in line):
                        syntax_error_lines.add(idx)
                    continue
                if open_mode == "md_quote" and any(ch in ("`", '"') for ch in line[:close_pos]):
                    syntax_error_lines.add(idx)
                after_quote = close_pos + len(quote_delim)
                open_mode = None
                end_col = _match_mindmap_dend(line, after_quote)
                if end_col is None:
                    syntax_error_lines.add(idx)
                else:
                    _record_shaped_trailing(
                        idx,
                        line,
                        end_col,
                        shaped_inline_class=shaped_inline_class,
                        inline_comment_lines=inline_comment_lines,
                        syntax_error_lines=syntax_error_lines,
                    )
                continue

            # open_mode == "unquoted"
            stop_pos = _find_unquoted_stop(line, 0)
            if stop_pos == -1:
                continue
            open_mode = None
            end_col = _match_mindmap_dend(line, stop_pos)
            if end_col is None:
                syntax_error_lines.add(idx)
            else:
                _record_shaped_trailing(
                    idx,
                    line,
                    end_col,
                    shaped_inline_class=shaped_inline_class,
                    inline_comment_lines=inline_comment_lines,
                    syntax_error_lines=syntax_error_lines,
                )
            continue

        stripped = line.lstrip()
        if not stripped:
            continue
        if stripped.startswith("%%{"):
            if "}%%" not in stripped[3:] and any("}%%" in later for later in lines[idx + 1 :]):
                open_mode = "directive"
                open_start_idx = idx
            continue
        if stripped.startswith("%%"):
            continue
        if stripped.startswith(":::"):
            # Bare indented ``:::`` (no trailing characters before newline)
            # consumes the newline in Mermaid's CLASS state without emitting NL,
            # causing a parse error if followed by a non-blank statement.
            if stripped == ":::" and _indent_of(line) > 0:
                for later in lines[idx + 1 :]:
                    if _is_mermaid_comment_line(later):
                        continue
                    if later.strip():
                        syntax_error_lines.add(idx)
                    break
            continue
        if stripped.lower().startswith("::icon("):
            close_paren = stripped.find(")", 7)
            if close_paren == -1:
                if _has_substring_ahead(lines, idx + 1, ")"):
                    open_mode = "icon"
                    open_start_idx = idx
                else:
                    syntax_error_lines.add(idx)
            else:
                _record_icon_trailing(
                    idx,
                    stripped[close_paren + 1 :],
                    inline_comment_lines=inline_comment_lines,
                    syntax_error_lines=syntax_error_lines,
                )
            continue
        if _MINDMAP_KEYWORD_PREFIX_RE.match(stripped):
            syntax_error_lines.add(idx)
            continue

        first_non_ws = len(line) - len(stripped)
        if line.startswith("-)", first_non_ws):
            delim_pos = first_non_ws
        else:
            delim_pos = -1
            for pos in range(first_non_ws, len(line)):
                if line[pos] in _MINDMAP_DELIMITER_CHARS:
                    delim_pos = pos
                    break
            if delim_pos == -1:
                continue

        dstart_end = _match_mindmap_dstart(
            line, delim_pos, at_content_start=(delim_pos == first_non_ws)
        )
        if dstart_end is None:
            # Bare `{` or `}` triggers a lexical error in Mermaid's mindmap lexer.
            syntax_error_lines.add(idx)
            continue

        raw_id = line[first_non_ws:delim_pos].strip()
        if raw_id and _MINDMAP_NODE_ID_TOKEN_RE.fullmatch(raw_id):
            shaped_node_ids.add(raw_id)

        if line.startswith('"`', dstart_end):
            quote_mode: Literal["quote", "md_quote"] | None = "md_quote"
            quote_delim = '`"'
            content_start = dstart_end + 2
        elif line.startswith('"', dstart_end):
            quote_mode = "quote"
            quote_delim = '"'
            content_start = dstart_end + 1
        else:
            quote_mode = None
            quote_delim = ""
            content_start = dstart_end

        if quote_mode is not None:
            close_pos = line.find(quote_delim, content_start)
            if close_pos == -1:
                if _has_substring_ahead(lines, idx + 1, quote_delim):
                    if quote_mode == "md_quote" and any(
                        ch in ("`", '"') for ch in line[content_start:]
                    ):
                        syntax_error_lines.add(idx)
                    open_mode = quote_mode
                    open_start_idx = idx
                else:
                    syntax_error_lines.add(idx)
                continue
            if close_pos == content_start:
                # Mermaid's NSTR/NSTR2 rules require at least 1 char inside quotes.
                syntax_error_lines.add(idx)
                continue
            if quote_mode == "md_quote" and any(
                ch in ("`", '"') for ch in line[content_start:close_pos]
            ):
                syntax_error_lines.add(idx)
                continue
            end_col = _match_mindmap_dend(line, close_pos + len(quote_delim))
            if end_col is None:
                syntax_error_lines.add(idx)
            else:
                _record_shaped_trailing(
                    idx,
                    line,
                    end_col,
                    shaped_inline_class=shaped_inline_class,
                    inline_comment_lines=inline_comment_lines,
                    syntax_error_lines=syntax_error_lines,
                )
            continue

        # In Mermaid's NODE state, NODE_DEND rules (including ``-)``) run before
        # unquoted NODE_DESCR, so an immediate closing delimiter has no descr.
        if _match_mindmap_dend(line, content_start) is not None:
            syntax_error_lines.add(idx)
            continue

        # Unquoted NODE_DESCR: scan until the first closing delimiter char.
        stop_pos = _find_unquoted_stop(line, content_start)
        if stop_pos == -1:
            if _has_unquoted_stop_ahead(lines, idx + 1):
                open_mode = "unquoted"
                open_start_idx = idx
            else:
                syntax_error_lines.add(idx)
            continue
        if stop_pos == content_start:
            syntax_error_lines.add(idx)
            continue
        end_col = _match_mindmap_dend(line, stop_pos)
        if end_col is None:
            syntax_error_lines.add(idx)
            continue
        _record_shaped_trailing(
            idx,
            line,
            end_col,
            shaped_inline_class=shaped_inline_class,
            inline_comment_lines=inline_comment_lines,
            syntax_error_lines=syntax_error_lines,
        )

    if open_mode is not None and open_start_idx != -1:
        syntax_error_lines.add(open_start_idx)

    return _MindmapLexScan(
        multiline_continuations=multiline_continuations,
        multiline_groups=multiline_groups,
        shaped_node_ids=shaped_node_ids,
        shaped_inline_class=shaped_inline_class,
        inline_comment_lines=inline_comment_lines,
        syntax_error_lines=syntax_error_lines,
    )


def _has_deeper_child(lines: list[str], index: int, indent: int, ignored_indices: set[int]) -> bool:
    """Return True when the next non-comment, non-decorator line is indented deeper."""
    for idx in range(index + 1, len(lines)):
        if idx in ignored_indices:
            continue
        candidate = lines[idx]
        stripped = candidate.strip()
        if not stripped or stripped.startswith("%%") or _is_mindmap_decorator(stripped):
            continue
        return _indent_of(candidate) > indent
    return False


def _split_trailing_comment(text: str) -> tuple[str, str]:
    """Split off a trailing ``%%`` comment (with its preceding spacing) outside quotes."""
    in_quote = False
    for idx in range(len(text) - 1):
        ch = text[idx]
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote and ch == "%" and text[idx + 1] == "%":
            comment_start = idx
            while comment_start > 0 and text[comment_start - 1] in (" ", "\t"):
                comment_start -= 1
            return text[:comment_start], text[comment_start:]
    return text, ""


def _split_css_declarations(spec: str) -> list[str]:
    """Split CSS declarations on top-level commas or semicolons outside quotes/parens."""
    parts: list[str] = []
    buf: list[str] = []
    paren_depth = 0
    in_quote: str | None = None
    for ch in spec:
        if in_quote:
            buf.append(ch)
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            buf.append(ch)
        elif ch == "(":
            paren_depth += 1
            buf.append(ch)
        elif ch == ")" and paren_depth > 0:
            paren_depth -= 1
            buf.append(ch)
        elif ch in (",", ";") and paren_depth == 0:
            segment = "".join(buf).strip()
            if segment:
                parts.append(segment)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _looks_like_css_value(prop: str, val: str) -> bool:
    """Return True when *val* looks like a CSS property value rather than prose."""
    cleaned = _CSS_IMPORTANT_SUFFIX_RE.sub("", val.strip()).strip()
    if not cleaned:
        return False
    if any(ch in _CSS_FORBIDDEN_VALUE_CHARS for ch in cleaned):
        return False
    if prop in ("font-family", "font"):
        return True
    if not any(ch.isspace() for ch in cleaned):
        return True
    if "#" in cleaned or "(" in cleaned or any(ch.isdigit() for ch in cleaned):
        return True
    if prop in _CSS_MULTIWORD_KEYWORD_PROPS:
        words = cleaned.lower().split()
        return bool(words) and all(word in _CSS_VALUE_KEYWORDS for word in words)
    return False


def _is_css_declaration_list(spec: str) -> bool:
    """Return True when *spec* is a comma/semicolon-separated CSS ``prop:val`` list."""
    body, _ = _split_trailing_comment(spec)
    body = body.strip().rstrip(";").strip()
    if not body:
        return False
    segments = _split_css_declarations(body)
    if not segments:
        return False
    prev_prop = ""
    for idx, segment in enumerate(segments):
        match = _CSS_DECL_RE.match(segment)
        if match:
            prop = match.group("prop").lower()
            if not (prop in _MERMAID_CSS_PROPERTIES or prop.startswith("--")):
                return False
            if not _looks_like_css_value(prop, match.group("val")):
                return False
            prev_prop = prop
            continue
        if idx > 0 and prev_prop == "font-family" and _CSS_FONT_FAMILY_CONT_RE.match(segment):
            continue
        if idx > 0 and prev_prop == "stroke-dasharray" and _CSS_DASHARRAY_CONT_RE.match(segment):
            continue
        return False
    return True


def _match_unambiguous_classdef(line: str) -> list[str] | None:
    """Return declared class names for an unambiguous ``classDef <names> <css>`` line."""
    match = _MINDMAP_CLASSDEF_CSS_RE.match(line)
    if not match or not _is_css_declaration_list(match.group("spec")):
        return None
    return [item.strip() for item in match.group("classes").split(",") if item.strip()]


def _match_empty_classdef_semi(line: str) -> list[str] | None:
    """Return class names for a bare semicolon-terminated ``classDef <names>;`` line."""
    match = _MINDMAP_CLASSDEF_EMPTY_SEMI_RE.match(line)
    if not match:
        return None
    return [item.strip() for item in match.group("classes").split(",") if item.strip()]


def _is_unambiguous_linkstyle(line: str) -> bool:
    """Return True for a valid flowchart ``linkStyle <idx|default> ...`` directive."""
    match = _MINDMAP_LINKSTYLE_RE.match(line)
    if not match:
        return False
    rest, _ = _split_trailing_comment(match.group("rest"))
    rest = rest.strip().rstrip(";").strip()
    if not rest:
        return False
    interp = _MINDMAP_LINKSTYLE_INTERPOLATE_RE.match(rest)
    if interp:
        extra = (interp.group("spec") or "").strip()
        return not extra or _is_css_declaration_list(extra)
    return _is_css_declaration_list(rest)


def _match_unambiguous_style_nodes(line: str) -> list[str] | None:
    """Return target node IDs for an unambiguous ``style <nodes> <css>`` line."""
    match = _MINDMAP_STYLE_RE.match(line)
    if not match or not _is_css_declaration_list(match.group("spec")):
        return None
    return [item.strip() for item in match.group("nodes").split(",") if item.strip()]


def _match_any_classdef(line: str) -> list[str] | None:
    """Return class names for a CSS or semicolon-terminated ``classDef`` line."""
    return _match_unambiguous_classdef(line) or _match_empty_classdef_semi(line)


def _is_style_or_linkstyle(line: str) -> bool:
    """Return True for an unambiguous flowchart ``style`` or ``linkStyle`` line."""
    return _match_unambiguous_style_nodes(line) is not None or _is_unambiguous_linkstyle(line)


def _strip_plain_inline_class(line: str, *, confirmed_classes: set[str]) -> str:
    """Strip attached ``:::class`` from an unshaped node only when proven by hard errors."""
    if not confirmed_classes:
        return line
    stripped = line.lstrip()
    if not stripped or stripped.startswith("%%") or _is_mindmap_decorator(stripped):
        return line
    match = _MINDMAP_PLAIN_INLINE_CLASS_RE.match(stripped)
    if not match:
        return line
    tokens = _extract_inline_class_tokens(match.group("classes"))
    if not tokens or not all(token in confirmed_classes for token in tokens):
        return line
    leading = line[: len(line) - len(stripped)]
    return f"{leading}{match.group('prefix')}"


def _clean_mindmap_line(idx: int, line: str, *, body: _MindmapBodyAnalysis) -> str:
    """Return *line* with any confirmed inline ``:::class`` annotation removed."""
    if idx in body.shaped_inline_class:
        return body.shaped_inline_class[idx][0]
    if idx in body.multiline_continuations:
        return line
    return _strip_plain_inline_class(line, confirmed_classes=body.confirmed_classes)


def _match_class_assign_at_non_child(
    line: str,
    *,
    confirmed_classes: set[str],
) -> list[str] | None:
    """Return assigned class names if a non-child ``class ...`` line is unambiguous.

    A bare three-word line ``class <word1> <word2>`` without a semicolon or
    confirmed class name is NOT treated as a directive, so duplicate roots like
    ``class object model`` are never silently deleted even when a child node
    happens to be named ``object``.
    """
    match = _MINDMAP_CLASS_ASSIGN_RE.match(line)
    if not match:
        return None
    node_ids = [item.strip() for item in match.group("nodes").split(",") if item.strip()]
    class_names = [item.strip() for item in match.group("classes").split(",") if item.strip()]
    has_semi = bool(match.group("semi"))
    uses_confirmed = any(name in confirmed_classes for name in class_names)
    if has_semi or uses_confirmed or len(node_ids) > 1 or len(class_names) > 1:
        return class_names
    return None


def _is_sole_root_candidate(
    lines: list[str],
    content_indices: list[int],
    after_pos: int,
    *,
    ignored_indices: set[int],
    confirmed_classes: set[str],
) -> bool:
    """Return True if the next non-ignored node at or after *after_pos* can stand alone as root.

    Prevents skipping a genuine root (whose label happens to look like
    ``classDef ...``) when doing so would promote two or more sibling children
    into invalid duplicate roots.
    """
    candidate_pos = after_pos
    while (
        candidate_pos < len(content_indices) and content_indices[candidate_pos] in ignored_indices
    ):
        candidate_pos += 1
    if candidate_pos >= len(content_indices):
        return False
    cand_idx = content_indices[candidate_pos]
    cand_indent = _indent_of(lines[cand_idx])
    has_child = False
    for later_idx in content_indices[candidate_pos + 1 :]:
        if later_idx in ignored_indices:
            continue
        later_line = lines[later_idx]
        later_indent = _indent_of(later_line)
        if later_indent > cand_indent:
            has_child = True
            continue
        # A shallower/same-indent line is only compatible with cand_idx being
        # the sole root if it is itself a trailing non-child directive.
        if _has_deeper_child(lines, later_idx, later_indent, ignored_indices):
            return False
        if (
            _match_any_classdef(later_line) is not None
            or _is_style_or_linkstyle(later_line)
            or _match_class_assign_at_non_child(later_line, confirmed_classes=confirmed_classes)
            is not None
        ):
            continue
        return False
    return has_child


def _collect_plain_inline_node_ids(
    lines: list[str],
    content_indices: list[int],
    *,
    confirmed_classes: set[str],
    ignored_indices: set[int],
) -> set[str]:
    """Return node IDs from unshaped ``Plain:::class`` lines whose classes are confirmed."""
    if not confirmed_classes:
        return set()
    ids: set[str] = set()
    for idx in content_indices:
        if idx in ignored_indices:
            continue
        stripped = lines[idx].lstrip()
        match = _MINDMAP_PLAIN_INLINE_CLASS_RE.match(stripped)
        if not match:
            continue
        tokens = _extract_inline_class_tokens(match.group("classes"))
        if tokens and all(token in confirmed_classes for token in tokens):
            prefix = match.group("prefix").strip()
            if _MINDMAP_NODE_ID_TOKEN_RE.fullmatch(prefix):
                ids.add(prefix)
    return ids


def _analyze_mindmap_body(lines: list[str], header_idx: int) -> _MindmapBodyAnalysis:
    """Classify flowchart styling errors in a Mermaid mindmap body.

    Pass 1 identifies hard Mermaid parser/runtime errors only:
    - Inline ``:::class`` suffixes on shaped nodes.
    - Non-child (pre-root or ``indent <= root_indent``) flowchart styling
      directives that cause ``There can be only one root`` or hijack the root.
    - Indented flowchart directives that themselves fail Mermaid's node lexer.

    Pass 2 runs *only* when Pass 1 found at least one hard flowchart styling
    error, and cleans up indented companion directives explicitly tied to the
    confirmed class names or shaped node IDs from the same diagram. Parser-valid
    indented educational labels and native standalone ``:::class`` decorators
    are preserved. Both passes converge to a fixed point so sanitization is
    strictly idempotent.
    """
    scan = _scan_mindmap_lines(lines, header_idx)

    broken_inline_classes: set[str] = set()
    for _, tokens in scan.shaped_inline_class.values():
        broken_inline_classes.update(tokens)

    known_node_ids: set[str] = set(scan.shaped_node_ids)
    content_indices: list[int] = []
    for idx in range(header_idx + 1, len(lines)):
        if idx in scan.multiline_continuations:
            continue
        line = lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("%%") or _is_mindmap_decorator(stripped):
            continue
        content_indices.append(idx)
        if _MINDMAP_NODE_ID_TOKEN_RE.fullmatch(stripped):
            known_node_ids.add(stripped)

    # Pre-scan class assignments sitting at or shallower than the very first
    # content line: such lines always trigger "There can be only one root" in
    # Mermaid and can confirm a leading col-0 ``classDef`` before the root.
    bottom_class_assign_classes: set[str] = set()
    if content_indices:
        first_indent = _indent_of(lines[content_indices[0]])
        for idx in content_indices[1:]:
            line = lines[idx]
            indent = _indent_of(line)
            if indent <= first_indent and not _has_deeper_child(
                lines, idx, indent, scan.multiline_continuations
            ):
                matched = _match_class_assign_at_non_child(
                    line,
                    confirmed_classes=broken_inline_classes,
                )
                if matched:
                    bottom_class_assign_classes.update(matched)

    hard_directive_indices: set[int] = set()
    directive_indices: set[int] = set()
    confirmed_classes: set[str] = set(broken_inline_classes)
    root_idx: int | None = None
    root_indent: int | None = None

    outer_changed = True
    while outer_changed:
        outer_changed = False

        # Pass 1a: locate the real root, skipping only unmistakable pre-root
        # flowchart styling directives (never skipping a valid root with siblings).
        root_idx = None
        root_indent = None
        for pos, idx in enumerate(content_indices):
            if idx in directive_indices:
                continue
            line = lines[idx]
            indent = _indent_of(line)
            ignored = scan.multiline_continuations | directive_indices
            has_child = _has_deeper_child(lines, idx, indent, ignored)
            classdef_names = _match_any_classdef(line)
            is_style_or_link = _is_style_or_linkstyle(line)

            if not has_child:
                if classdef_names is not None:
                    hard_directive_indices.add(idx)
                    directive_indices.add(idx)
                    confirmed_classes.update(classdef_names)
                    outer_changed = True
                    continue
                if is_style_or_link:
                    hard_directive_indices.add(idx)
                    directive_indices.add(idx)
                    outer_changed = True
                    continue
                class_names = _match_class_assign_at_non_child(
                    line,
                    confirmed_classes=confirmed_classes,
                )
                if class_names is not None:
                    hard_directive_indices.add(idx)
                    directive_indices.add(idx)
                    confirmed_classes.update(class_names)
                    outer_changed = True
                    continue
            else:
                candidate_confirmed = confirmed_classes | bottom_class_assign_classes
                has_preroot_before = any(d < idx for d in hard_directive_indices)
                sole_next_root = _is_sole_root_candidate(
                    lines,
                    content_indices,
                    pos + 1,
                    ignored_indices=ignored | {idx},
                    confirmed_classes=candidate_confirmed,
                )
                if (
                    sole_next_root
                    and (idx in scan.syntax_error_lines or has_preroot_before)
                    and (classdef_names is not None or is_style_or_link)
                ):
                    hard_directive_indices.add(idx)
                    directive_indices.add(idx)
                    if classdef_names:
                        confirmed_classes.update(classdef_names)
                    outer_changed = True
                    continue
                if (
                    sole_next_root
                    and classdef_names is not None
                    and any(name in candidate_confirmed for name in classdef_names)
                ):
                    hard_directive_indices.add(idx)
                    directive_indices.add(idx)
                    confirmed_classes.update(classdef_names)
                    outer_changed = True
                    continue

            root_idx = idx
            root_indent = indent
            break

        # Pass 1b: classify remaining non-child (indent <= root_indent) directives
        # and syntax-error indented directives to a fixed point so stacked
        # directives at different indents do not mask each other as fake children.
        if root_idx is not None and root_indent is not None:
            pass1_changed = True
            while pass1_changed:
                pass1_changed = False
                ignored = scan.multiline_continuations | directive_indices
                non_child_class_candidates: list[int] = []
                for idx in content_indices:
                    if idx <= root_idx or idx in directive_indices:
                        continue
                    line = lines[idx]
                    indent = _indent_of(line)
                    if _has_deeper_child(lines, idx, indent, ignored):
                        continue
                    if indent <= root_indent:
                        classdef_names = _match_any_classdef(line)
                        if classdef_names is not None:
                            hard_directive_indices.add(idx)
                            directive_indices.add(idx)
                            confirmed_classes.update(classdef_names)
                            pass1_changed = True
                            outer_changed = True
                            continue
                        if _is_style_or_linkstyle(line):
                            hard_directive_indices.add(idx)
                            directive_indices.add(idx)
                            pass1_changed = True
                            outer_changed = True
                            continue
                        if _MINDMAP_CLASS_ASSIGN_RE.match(line):
                            non_child_class_candidates.append(idx)
                    elif idx in scan.syntax_error_lines:
                        classdef_names = _match_unambiguous_classdef(line)
                        if classdef_names is not None:
                            hard_directive_indices.add(idx)
                            directive_indices.add(idx)
                            confirmed_classes.update(classdef_names)
                            pass1_changed = True
                            outer_changed = True
                        elif _is_style_or_linkstyle(line):
                            hard_directive_indices.add(idx)
                            directive_indices.add(idx)
                            pass1_changed = True
                            outer_changed = True

                for idx in non_child_class_candidates:
                    class_names = _match_class_assign_at_non_child(
                        lines[idx],
                        confirmed_classes=confirmed_classes,
                    )
                    if class_names is not None:
                        hard_directive_indices.add(idx)
                        directive_indices.add(idx)
                        confirmed_classes.update(class_names)
                        pass1_changed = True
                        outer_changed = True

        # A broken inline class on another node does not turn ordinary
        # child text into a style directive.
        styled_ids = {
            match.group(1)
            for idx in scan.shaped_inline_class
            if (match := re.match(r"\s*([\w-]+)(?=[\[\(\{])", lines[idx]))
        }
        has_hard_flowchart_error = bool(scan.shaped_inline_class or hard_directive_indices)

        # Pass 2: only when hard flowchart errors exist, strip indented companion
        # directives that explicitly cross-reference confirmed classes or shaped IDs.
        if has_hard_flowchart_error and root_idx is not None and root_indent is not None:
            changed = True
            while changed:
                changed = False
                ignored = scan.multiline_continuations | directive_indices
                effective_node_ids = known_node_ids | _collect_plain_inline_node_ids(
                    lines,
                    content_indices,
                    confirmed_classes=confirmed_classes,
                    ignored_indices=ignored,
                )
                for idx in content_indices:
                    if idx == root_idx or idx in directive_indices:
                        continue
                    line = lines[idx]
                    indent = _indent_of(line)
                    if _has_deeper_child(lines, idx, indent, ignored):
                        continue

                    if indent <= root_indent and idx > root_idx:
                        classdef_names = _match_any_classdef(line)
                        if classdef_names is not None:
                            directive_indices.add(idx)
                            confirmed_classes.update(classdef_names)
                            changed = True
                            outer_changed = True
                            continue
                        if _is_style_or_linkstyle(line):
                            directive_indices.add(idx)
                            changed = True
                            outer_changed = True
                            continue
                        class_names = _match_class_assign_at_non_child(
                            line,
                            confirmed_classes=confirmed_classes,
                        )
                        if class_names is not None:
                            directive_indices.add(idx)
                            confirmed_classes.update(class_names)
                            changed = True
                            outer_changed = True
                            continue

                    classdef_names = _match_any_classdef(line)
                    if classdef_names and any(name in confirmed_classes for name in classdef_names):
                        directive_indices.add(idx)
                        confirmed_classes.update(classdef_names)
                        changed = True
                        outer_changed = True
                        continue

                    class_match = _MINDMAP_CLASS_ASSIGN_RE.match(line)
                    if class_match:
                        node_ids = [
                            item.strip()
                            for item in class_match.group("nodes").split(",")
                            if item.strip()
                        ]
                        class_names = [
                            item.strip()
                            for item in class_match.group("classes").split(",")
                            if item.strip()
                        ]
                        if (
                            node_ids
                            and class_names
                            and all(nid in effective_node_ids for nid in node_ids)
                            and all(name in confirmed_classes for name in class_names)
                        ):
                            directive_indices.add(idx)
                            changed = True
                            outer_changed = True
                            continue

                    style_nodes = _match_unambiguous_style_nodes(line)
                    if style_nodes and all(nid in styled_ids for nid in style_nodes):
                        directive_indices.add(idx)
                        changed = True
                        outer_changed = True

            # If stripping companion directives left a directive-shaped root with
            # no remaining children, drop it now so sanitization is strictly idempotent.
            final_ignored = scan.multiline_continuations | directive_indices
            if not _has_deeper_child(lines, root_idx, root_indent, final_ignored):
                root_line = lines[root_idx]
                if (
                    _match_any_classdef(root_line) is not None
                    or _is_style_or_linkstyle(root_line)
                    or _match_class_assign_at_non_child(
                        root_line,
                        confirmed_classes=confirmed_classes,
                    )
                    is not None
                ):
                    directive_indices.add(root_idx)
                    outer_changed = True

    # Decorators that followed a stripped pre-root or emptied directive root
    # would otherwise become leading orphan decorators and crash Mermaid's
    # ``MindmapDB.decorateNode`` with ``Cannot set properties of undefined``.
    surviving_root_idx = None if root_idx is None or root_idx in directive_indices else root_idx
    orphan_decorator_indices: set[int] = set()
    if directive_indices:
        seen_stripped_directive = False
        for idx in range(header_idx + 1, len(lines)):
            if surviving_root_idx is not None and idx >= surviving_root_idx:
                break
            if idx in scan.multiline_continuations:
                continue
            if idx in directive_indices:
                seen_stripped_directive = True
                continue
            stripped = lines[idx].strip()
            if seen_stripped_directive and _is_mindmap_decorator(stripped):
                orphan_decorator_indices.add(idx)
                orphan_decorator_indices.update(scan.multiline_groups.get(idx, ()))

    remaining_syntax_errors = scan.syntax_error_lines - directive_indices - orphan_decorator_indices
    return _MindmapBodyAnalysis(
        root_idx=surviving_root_idx,
        root_indent=root_indent if surviving_root_idx is not None else None,
        multiline_continuations=scan.multiline_continuations,
        directive_indices=directive_indices,
        orphan_decorator_indices=orphan_decorator_indices,
        shaped_inline_class=scan.shaped_inline_class,
        inline_comment_lines=scan.inline_comment_lines,
        confirmed_classes=confirmed_classes,
        syntax_error_lines=remaining_syntax_errors,
    )


def _has_surviving_blank_line_after(
    lines: list[str],
    start_idx: int,
    *,
    multiline_continuations: set[int],
    require_following_node: bool,
) -> bool:
    """Return True if a blank line after *start_idx* survives Mermaid's ``cleanupComments``.

    Mermaid's ``cleanupComments`` uses ``/^\\s*%%(?!{)[^\\n]+\\n?/gm``, so blank
    lines immediately preceding a full-line ``%%`` comment are absorbed along
    with the comment, while a blank line (or removed ``%%{...}%%`` directive)
    followed by an actual node or decorator survives into ``mindmap.jison``.
    """
    pending_blank = False
    for idx in range(start_idx + 1, len(lines)):
        if idx in multiline_continuations:
            continue
        line = lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("%%{"):
            pending_blank = True
            continue
        if _is_mermaid_comment_line(line):
            # ``^\s*%%...`` consumes any preceding blank lines together with the comment.
            pending_blank = False
            continue
        if stripped.startswith("%%"):
            # Bare ``%%`` is not stripped by ``cleanupComments``; it lexes as SPACELINE.
            return pending_blank
        return pending_blank
    return False if require_following_node else False


def _has_mindmap_header_layout_error(
    lines: list[str],
    header_idx: int,
    *,
    multiline_continuations: set[int],
) -> bool:
    """Return True if the bare ``mindmap`` header has trailing spaces or a surviving blank line.

    In Mermaid's ``mindmap.jison``, ``[\\s]+[\\n]`` (``SPACELINE``) has higher
    precedence than ``[\\n]+`` (``NL``), so trailing whitespace on a bare
    ``mindmap`` header line or a surviving blank line between ``mindmap`` and
    the root node fails with ``Expecting 'SPACELINE', 'NL', 'EOF', got 'SPACELIST'``.
    When the header line carries an inline ``%%`` comment, that comment emits
    ``SPACELINE`` and terminates the statement cleanly, so a subsequent blank
    line is parser-valid in Mermaid.
    """
    header_line = lines[header_idx]
    if "%%" in header_line:
        return False
    if header_line.rstrip(" \t") != header_line:
        return True
    return _has_surviving_blank_line_after(
        lines,
        header_idx,
        multiline_continuations=multiline_continuations,
        require_following_node=True,
    )


def _has_blank_after_inline_comment(
    lines: list[str],
    *,
    inline_comment_lines: set[int],
    multiline_continuations: set[int],
) -> bool:
    """Return True if a shaped node or ``::icon`` with inline ``%%`` is followed by a blank line.

    In Mermaid's ``mindmap.jison``, an inline ``%%`` comment after a shaped node
    or ``::icon(...)`` supplies ``stop -> SPACELINE``, so a surviving blank line
    before the next statement lexes as a dangling ``statement -> SPACELINE`` and
    fails with ``Expecting 'SPACELINE', 'NL', 'EOF', got 'SPACELIST'``.
    """
    for idx in sorted(inline_comment_lines):
        if _has_surviving_blank_line_after(
            lines,
            idx,
            multiline_continuations=multiline_continuations,
            require_following_node=True,
        ):
            return True
    return False


def _collapse_sanitized_lines(
    kept: list[tuple[int, str]],
    *,
    header_idx: int,
    multiline_continuations: set[int],
    inline_comment_lines: set[int],
) -> list[str]:
    """Normalize blank lines after stripping without touching multiline node text."""
    # Trim trailing whitespace on the bare ``mindmap`` header line so Mermaid's
    # lexer never sees ``SPACELINE`` immediately after ``MINDMAP``.
    output: list[str] = []
    seen_first_node = False
    prev_was_blank = False
    prev_was_inline_comment = False

    for orig_idx, text in kept:
        if orig_idx == header_idx:
            if "%%" not in text:
                text = text.rstrip(" \t")
            output.append(text)
            prev_was_blank = False
            prev_was_inline_comment = False
            continue
        if orig_idx < header_idx or orig_idx in multiline_continuations:
            output.append(text)
            prev_was_blank = False
            prev_was_inline_comment = orig_idx in inline_comment_lines
            continue

        stripped = text.strip()
        if not stripped:
            if not seen_first_node or prev_was_inline_comment:
                # Drop blank lines left between ``mindmap`` and root, or right
                # after a shaped node / icon carrying an inline ``%%`` comment.
                continue
            if prev_was_blank:
                continue
            output.append(text)
            prev_was_blank = True
            continue

        if not stripped.startswith("%%"):
            seen_first_node = True
        output.append(text)
        prev_was_blank = False
        if not _is_mermaid_comment_line(text):
            prev_was_inline_comment = orig_idx in inline_comment_lines

    while output and not output[-1].strip():
        output.pop()
    return output


def sanitize_mermaid_mindmap(code: str) -> str:
    """Strip flowchart-only styling syntax from Mermaid ``mindmap`` diagrams.

    Non-mindmap diagrams (such as ``flowchart`` or ``graph``, where ``classDef``,
    ``class``, ``style``, ``linkStyle``, and inline ``:::class`` are valid) are
    returned unchanged. Parser-valid indented mindmap labels and native
    standalone ``:::class`` decorators are preserved.
    """
    if not code:
        return code
    lines = code.splitlines()
    header_idx = find_mindmap_header_index(lines, allow_preamble=True)
    if header_idx is None:
        return code

    body = _analyze_mindmap_body(lines, header_idx)
    dropped_indices = body.directive_indices | body.orphan_decorator_indices
    changed = False
    kept: list[tuple[int, str]] = [(idx, lines[idx]) for idx in range(header_idx + 1)]

    for idx in range(header_idx + 1, len(lines)):
        line = lines[idx]
        if idx in dropped_indices:
            changed = True
            continue
        cleaned = _clean_mindmap_line(idx, line, body=body)
        if cleaned != line:
            changed = True
        kept.append((idx, cleaned))

    if not changed:
        return code

    cleaned_lines = _collapse_sanitized_lines(
        kept,
        header_idx=header_idx,
        multiline_continuations=body.multiline_continuations,
        inline_comment_lines=body.inline_comment_lines,
    )
    result = "\n".join(cleaned_lines)
    if code.endswith("\n"):
        return f"{result}\n"
    return result


def validate_mermaid_mindmap(text: str, *, allow_preamble: bool) -> tuple[bool, str]:
    """Validate Mermaid ``mindmap`` structure and reject flowchart-only syntax."""
    if text.startswith("```"):
        return False, "Mermaid mindmap output must be raw DSL without a Markdown fence."
    lines = text.splitlines()
    header_idx = find_mindmap_header_index(lines, allow_preamble=allow_preamble)
    if header_idx is None:
        return False, "Mermaid mindmap output must start with the `mindmap` keyword."

    body = _analyze_mindmap_body(lines, header_idx)
    if body.directive_indices or body.shaped_inline_class:
        return False, MINDMAP_FLOWCHART_SYNTAX_ERROR
    for idx in range(header_idx + 1, len(lines)):
        if _clean_mindmap_line(idx, lines[idx], body=body) != lines[idx]:
            return False, MINDMAP_FLOWCHART_SYNTAX_ERROR
    if body.syntax_error_lines:
        return False, _MINDMAP_NODE_SYNTAX_ERROR

    node_lines: list[tuple[str, int]] = []
    for idx in range(header_idx + 1, len(lines)):
        if idx in body.multiline_continuations:
            continue
        line = lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        if _is_mindmap_decorator(stripped):
            if not node_lines:
                return (
                    False,
                    "Mermaid mindmap decorators (::icon, :::class) must appear after a node.",
                )
            continue
        node_lines.append((line, _indent_of(line)))

    if not node_lines:
        return False, "Mermaid mindmap output must contain exactly one non-empty root node."
    if _has_mindmap_header_layout_error(
        lines, header_idx, multiline_continuations=body.multiline_continuations
    ):
        return False, _MINDMAP_HEADER_BLANK_LINE_ERROR
    if _has_blank_after_inline_comment(
        lines,
        inline_comment_lines=body.inline_comment_lines,
        multiline_continuations=body.multiline_continuations,
    ):
        return False, _MINDMAP_INLINE_COMMENT_BLANK_LINE_ERROR
    first_root_indent = node_lines[0][1]
    if any(indent <= first_root_indent for _, indent in node_lines[1:]):
        return False, "Mermaid mindmap output must contain exactly one non-empty root node."
    if not any(indent > first_root_indent for _, indent in node_lines[1:]):
        return False, "Mermaid mindmap output needs at least one child branch."
    return True, ""


__all__ = [
    "MINDMAP_FLOWCHART_SYNTAX_ERROR",
    "find_frontmatter_end_index",
    "find_mindmap_header_index",
    "sanitize_mermaid_mindmap",
    "validate_mermaid_mindmap",
]
