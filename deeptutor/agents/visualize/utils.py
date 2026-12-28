"""Utility helpers for the visualize pipeline."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re

import defusedxml.ElementTree as ET

from deeptutor.agents._shared.json_output import extract_json_object

_MERMAID_KEYWORDS = (
    "graph",
    "flowchart",
    "sequenceDiagram",
    "classDiagram",
    "stateDiagram-v2",
    "stateDiagram",
    "erDiagram",
    "gantt",
    "mindmap",
    "pie",
    "journey",
    "gitGraph",
    "timeline",
    "quadrantChart",
    "requirementDiagram",
    "sankey-beta",
    "xychart-beta",
    "block-beta",
    "C4Context",
)

# Flowchart-only styling statements that Mermaid's mindmap grammar does not
# support. Mermaid's mindmap lexer treats any indented plain line under the
# root as an ordinary child node label, so sanitizer/validator decisions are
# strictly grounded in Mermaid's grammar:
#   1. Hard Mermaid errors are always detected and stripped: inline `:::class`
#      suffixes on shaped nodes, non-child (`indent <= root_indent` or
#      pre-root) flowchart styling directives, and indented flowchart
#      directives that themselves fail Mermaid's node lexer (e.g. `rgba(...),`).
#   2. Parser-valid indented child labels (including educational CSS/Mermaid
#      examples such as `style Node color: red` or `classDef CSS fill:red`)
#      are preserved unless explicitly cross-referenced by a hard flowchart
#      styling error in the same diagram.
_MINDMAP_HEADER_RE = re.compile(r"^mindmap(?:\s*%%.*)?$")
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
    r"^interpolate\s+[A-Za-z][\w-]*(?:\s+(?P<spec>.+))?$",
    re.IGNORECASE,
)
_MINDMAP_STYLE_RE = re.compile(r"^\s*style\s+(?P<nodes>[\w-]+(?:\s*,\s*[\w-]+)*)\s+(?P<spec>.+)$")
_MINDMAP_CLASS_ASSIGN_RE = re.compile(
    r"^\s*class\s+(?P<nodes>[\w-]+(?:\s*,\s*[\w-]+)*)\s+"
    r"(?P<classes>[A-Za-z_][\w-]*(?:\s*,\s*[A-Za-z_][\w-]*)*)"
    r"(?P<semi>;)?(?:\s*%%.*)?\s*$"
)
_MINDMAP_TRAILING_INLINE_CLASS_RE = re.compile(
    r"^\s*(?P<classes>:::[\w-]+(?:(?:[ \t]+|\s*,\s*)[\w-]+)*"
    r"(?:\s*:::[\w-]+(?:(?:[ \t]+|\s*,\s*)[\w-]+)*)*)"
    r"(?P<semi>\s*;)?(?P<comment>[ \t]*%%.*)?\s*$"
)
_MINDMAP_PLAIN_INLINE_CLASS_RE = re.compile(
    r"^(?P<prefix>\S.*?)"
    r"(?P<classes>(?:\s*(?<!:):::[\w-]+(?:(?:[ \t]+|\s*,\s*)[\w-]+)*)+)"
    r"(?P<semi>;)?\s*$"
)
_MINDMAP_STANDALONE_CLASS_RE = re.compile(r"^\s*(?<!:):::([\w-]+(?:(?:[ \t]+|\s*,\s*)[\w-]+)*)\s*$")
_MINDMAP_NODE_ID_TOKEN_RE = re.compile(r"^[\w-]+$")
_MINDMAP_DSTART_TOKENS = ("(-", "))", "((", "{{", "(", "[", ")")
_MINDMAP_DEND_TOKENS = ("))", ")", "]", "}}", "(-", "-)", "((", "(")
_MINDMAP_DELIMITER_CHARS = frozenset("([){}")
_MINDMAP_UNQUOTED_STOP_CHARS = frozenset(")](}")
_CSS_DECL_RE = re.compile(r"^(?P<prop>--[A-Za-z0-9_-]+|[A-Za-z][A-Za-z-]*)\s*:\s*(?P<val>.+)$")
_CSS_IMPORTANT_SUFFIX_RE = re.compile(r"\s*!important\s*$", re.IGNORECASE)
_CSS_FONT_FAMILY_CONT_RE = re.compile(r"""^['"]?[A-Za-z][\w\s-]*['"]?$""")
_CSS_DASHARRAY_CONT_RE = re.compile(r"^\d+(?:\.\d+)?(?:px|%|em|rem)?$", re.IGNORECASE)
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
_MINDMAP_FLOWCHART_SYNTAX_ERROR = (
    "Mermaid mindmap does not support flowchart styling directives "
    "(classDef, class, style, linkStyle) or inline :::class annotations."
)


@dataclass(frozen=True, slots=True)
class _MindmapLexScan:
    quote_continuations: set[int]
    shaped_node_ids: set[str]
    shaped_inline_class: dict[int, tuple[str, list[str]]]
    syntax_error_lines: set[int]


@dataclass(frozen=True, slots=True)
class _MindmapBodyAnalysis:
    root_idx: int | None
    root_indent: int | None
    quote_continuations: set[int]
    directive_indices: set[int]
    shaped_inline_class: dict[int, tuple[str, list[str]]]
    confirmed_classes: set[str]


def extract_code_block(text: str, language: str = "") -> str:
    """Extract a fenced code block from LLM output.

    If *language* is given the block must start with that tag;
    otherwise any triple-backtick fence is accepted.
    """
    # Closing fence may sit on the same line as the last content line.
    if language:
        pattern = rf"```{re.escape(language)}\s*\n([\s\S]*?)\n?```"
    else:
        pattern = r"```[A-Za-z]*\s*\n([\s\S]*?)\n?```"
    match = re.search(pattern, text or "", re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return (text or "").strip()


def is_valid_html_document(html: str) -> bool:
    """Heuristic check that *html* looks like a renderable HTML fragment."""
    if not html:
        return False
    lowered = html.lower()
    return "<html" in lowered or "<!doctype" in lowered or "<body" in lowered or "<div" in lowered


def build_fallback_html(*, title: str, summary: str = "", note: str = "") -> str:
    """Build a minimal, self-contained fallback HTML page.

    Used when the model fails to produce a renderable HTML document, so the
    user still gets *something* shown in the iframe instead of a blank panel.
    """
    safe_title = (title or "Visualization").strip() or "Visualization"
    safe_summary = (summary or "").replace("\n", "<br>") or (
        "The model did not return a renderable HTML document."
    )
    safe_note = (note or "").replace("\n", "<br>")

    note_block = (
        f'<div class="note"><strong>Note:</strong><br>{safe_note}</div>' if safe_note else ""
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{safe_title}</title>
<style>
  *{{margin:0;padding:0;box-sizing:border-box;}}
  body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
       background:linear-gradient(135deg,#F8FAFC 0%,#EFF6FF 100%);
       min-height:100vh;padding:2rem;color:#1E293B;}}
  .card{{max-width:760px;margin:0 auto;background:#fff;border-radius:16px;
        padding:1.75rem 2rem;box-shadow:0 4px 6px -1px rgba(0,0,0,.08);}}
  h1{{color:#1E40AF;font-size:1.4rem;margin-bottom:1rem;}}
  .summary{{line-height:1.7;color:#475569;}}
  .note{{margin-top:1rem;padding:0.9rem 1rem;background:#FEF3C7;
        border-left:4px solid #F59E0B;border-radius:0 8px 8px 0;color:#92400E;}}
</style>
</head>
<body>
  <div class="card">
    <h1>{safe_title}</h1>
    <div class="summary">{safe_summary}</div>
    {note_block}
  </div>
</body>
</html>"""


def _strip_outer_fence(text: str) -> str:
    """Drop a single wrapping triple-backtick fence, if present."""
    stripped = (text or "").strip()
    match = re.match(r"^```[A-Za-z]*\s*\n?([\s\S]*?)\n?```$", stripped)
    return match.group(1).strip() if match else stripped


def _find_mindmap_header_index(lines: list[str], *, allow_preamble: bool = True) -> int | None:
    """Return the index of the leading ``mindmap`` keyword line, or ``None``.

    Leading blank lines and ``%%`` comments/directives are skipped before
    matching ``mindmap``. When *allow_preamble* is True, leading YAML
    frontmatter (``---`` ... ``---``) is also skipped.
    """
    idx = 0
    total = len(lines)
    while idx < total and not lines[idx].strip():
        idx += 1
    if allow_preamble and idx < total and lines[idx].strip() == "---":
        for candidate in range(idx + 1, total):
            if lines[candidate].strip() == "---":
                idx = candidate + 1
                break
    while idx < total:
        stripped = lines[idx].strip()
        if not stripped or stripped.startswith("%%"):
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


def _record_shaped_trailing(
    line_idx: int,
    line: str,
    end_col: int,
    *,
    shaped_inline_class: dict[int, tuple[str, list[str]]],
    syntax_error_lines: set[int],
) -> None:
    """Classify text following a shaped mindmap node's closing delimiter."""
    trailing = line[end_col:]
    if not trailing.strip() or trailing.lstrip().startswith("%%"):
        return
    inline_match = _MINDMAP_TRAILING_INLINE_CLASS_RE.match(trailing)
    if inline_match:
        tokens = _extract_inline_class_tokens(inline_match.group("classes"))
        if tokens:
            comment = inline_match.group("comment") or ""
            shaped_inline_class[line_idx] = (f"{line[:end_col]}{comment}", tokens)
            return
    syntax_error_lines.add(line_idx)


def _scan_mindmap_lines(lines: list[str], header_idx: int) -> _MindmapLexScan:
    """Mirror Mermaid's mindmap node-line lexer for shaped nodes and multiline quotes.

    Mermaid's mindmap lexer treats ``NODE_ID`` as ``[^(\\[\\n){}]+`` and only
    enters ``NODE`` state on a delimiter token (``(-``, ``-)``, ``))``, ``)``,
    ``((``, ``{{``, ``(``, ``[``). Inside ``NODE``, quoted labels (``"..."`` or
    ``"`...`"``) may span multiple lines; once ``NODE_DEND`` returns to
    ``INITIAL``, any non-comment trailing token (such as ``:::class`` or
    ``,stroke:#333`` after ``rgba(...)``) is a hard Mermaid parse error.
    """
    quote_continuations: set[int] = set()
    shaped_node_ids: set[str] = set()
    shaped_inline_class: dict[int, tuple[str, list[str]]] = {}
    syntax_error_lines: set[int] = set()
    open_quote_token: str | None = None

    for idx in range(header_idx + 1, len(lines)):
        line = lines[idx]
        if open_quote_token is not None:
            quote_continuations.add(idx)
            close_pos = line.find(open_quote_token)
            if close_pos == -1:
                continue
            after_quote = close_pos + len(open_quote_token)
            open_quote_token = None
            end_col = _match_mindmap_dend(line, after_quote)
            if end_col is None:
                syntax_error_lines.add(idx)
            else:
                _record_shaped_trailing(
                    idx,
                    line,
                    end_col,
                    shaped_inline_class=shaped_inline_class,
                    syntax_error_lines=syntax_error_lines,
                )
            continue

        stripped = line.lstrip()
        if (
            not stripped
            or stripped.startswith("%%")
            or stripped.startswith("::icon(")
            or stripped.startswith(":::")
        ):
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
            quote_token = '`"'
            content_start = dstart_end + 2
        elif line.startswith('"', dstart_end):
            quote_token = '"'
            content_start = dstart_end + 1
        else:
            quote_token = None
            content_start = dstart_end

        if quote_token is not None:
            close_pos = line.find(quote_token, content_start)
            if close_pos == -1:
                if any(quote_token in later for later in lines[idx + 1 :]):
                    open_quote_token = quote_token
                else:
                    syntax_error_lines.add(idx)
                continue
            end_col = _match_mindmap_dend(line, close_pos + len(quote_token))
            if end_col is None:
                syntax_error_lines.add(idx)
            else:
                _record_shaped_trailing(
                    idx,
                    line,
                    end_col,
                    shaped_inline_class=shaped_inline_class,
                    syntax_error_lines=syntax_error_lines,
                )
            continue

        # Unquoted NODE_DESCR: scan until the first closing delimiter character.
        stop_pos = -1
        for pos in range(content_start, len(line)):
            if line[pos] in _MINDMAP_UNQUOTED_STOP_CHARS:
                stop_pos = pos
                break
        if stop_pos == -1 or stop_pos == content_start:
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
            syntax_error_lines=syntax_error_lines,
        )

    return _MindmapLexScan(
        quote_continuations=quote_continuations,
        shaped_node_ids=shaped_node_ids,
        shaped_inline_class=shaped_inline_class,
        syntax_error_lines=syntax_error_lines,
    )


def _has_deeper_child(lines: list[str], index: int, indent: int, ignored_indices: set[int]) -> bool:
    """Return True when the next non-comment, non-ignored line is indented deeper."""
    for idx in range(index + 1, len(lines)):
        if idx in ignored_indices:
            continue
        candidate = lines[idx]
        stripped = candidate.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        return (len(candidate) - len(candidate.lstrip())) > indent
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
    if prop in ("font-family", "font"):
        return True
    if not any(ch.isspace() for ch in cleaned):
        return True
    return "#" in cleaned or "(" in cleaned or any(ch.isdigit() for ch in cleaned)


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


def _strip_plain_inline_class(line: str, *, confirmed_classes: set[str]) -> str:
    """Strip ``:::class`` from an unshaped node only when proven by hard errors."""
    if not confirmed_classes:
        return line
    stripped = line.lstrip()
    if not stripped or stripped.startswith("%%") or _MINDMAP_STANDALONE_CLASS_RE.match(line):
        return line
    body, comment = _split_trailing_comment(stripped)
    match = _MINDMAP_PLAIN_INLINE_CLASS_RE.match(body)
    if not match:
        return line
    tokens = _extract_inline_class_tokens(match.group("classes"))
    if not tokens or not all(token in confirmed_classes for token in tokens):
        return line
    leading = line[: len(line) - len(stripped)]
    prefix = match.group("prefix").rstrip()
    return f"{leading}{prefix}{comment}"


def _clean_mindmap_line(idx: int, line: str, *, body: _MindmapBodyAnalysis) -> str:
    """Return *line* with any confirmed inline ``:::class`` annotation removed."""
    if idx in body.shaped_inline_class:
        return body.shaped_inline_class[idx][0]
    if idx in body.quote_continuations:
        return line
    return _strip_plain_inline_class(line, confirmed_classes=body.confirmed_classes)


def _match_class_assign_at_non_child(
    line: str,
    *,
    confirmed_classes: set[str],
    known_node_ids: set[str],
) -> list[str] | None:
    """Return assigned class names if a non-child ``class ...`` line is unambiguous."""
    match = _MINDMAP_CLASS_ASSIGN_RE.match(line)
    if not match:
        return None
    node_ids = [item.strip() for item in match.group("nodes").split(",") if item.strip()]
    class_names = [item.strip() for item in match.group("classes").split(",") if item.strip()]
    has_semi = bool(match.group("semi"))
    uses_confirmed = any(name in confirmed_classes for name in class_names)
    targets_known = bool(node_ids) and all(nid in known_node_ids for nid in node_ids)
    if has_semi or uses_confirmed or targets_known or len(node_ids) > 1 or len(class_names) > 1:
        return class_names
    return None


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
    indented educational labels are never modified or rejected.
    """
    scan = _scan_mindmap_lines(lines, header_idx)

    broken_inline_classes: set[str] = set()
    for _, tokens in scan.shaped_inline_class.values():
        broken_inline_classes.update(tokens)

    known_node_ids: set[str] = set(scan.shaped_node_ids)
    content_indices: list[int] = []
    for idx in range(header_idx + 1, len(lines)):
        if idx in scan.quote_continuations:
            continue
        line = lines[idx]
        stripped = line.strip()
        if (
            not stripped
            or stripped.startswith("%%")
            or stripped.startswith("::icon(")
            or stripped.startswith(":::")
        ):
            continue
        content_indices.append(idx)
        if _MINDMAP_NODE_ID_TOKEN_RE.fullmatch(stripped):
            known_node_ids.add(stripped)

    # Pre-scan class assignments sitting at or shallower than the very first
    # content line: such lines always trigger "There can be only one root" in
    # Mermaid and can confirm a leading col-0 ``classDef`` before the root.
    bottom_class_assign_classes: set[str] = set()
    if content_indices:
        first_indent = len(lines[content_indices[0]]) - len(lines[content_indices[0]].lstrip())
        for idx in content_indices[1:]:
            line = lines[idx]
            indent = len(line) - len(line.lstrip())
            if indent <= first_indent and not _has_deeper_child(
                lines, idx, indent, scan.quote_continuations
            ):
                matched = _match_class_assign_at_non_child(
                    line,
                    confirmed_classes=broken_inline_classes,
                    known_node_ids=known_node_ids,
                )
                if matched:
                    bottom_class_assign_classes.update(matched)

    hard_directive_indices: set[int] = set()
    stripped_classdef_names: set[str] = set()
    confirmed_classes: set[str] = set(broken_inline_classes)

    # Pass 1a: locate the real root, skipping only unmistakable pre-root
    # flowchart styling directives (never skipping a valid root with children).
    root_idx: int | None = None
    root_indent: int | None = None
    for pos, idx in enumerate(content_indices):
        line = lines[idx]
        indent = len(line) - len(line.lstrip())
        has_child = _has_deeper_child(lines, idx, indent, scan.quote_continuations)
        classdef_names = _match_any_classdef(line)
        is_style_or_link = _is_style_or_linkstyle(line)

        if not has_child:
            if classdef_names is not None:
                hard_directive_indices.add(idx)
                stripped_classdef_names.update(classdef_names)
                confirmed_classes.update(classdef_names)
                continue
            if is_style_or_link:
                hard_directive_indices.add(idx)
                continue
            class_names = _match_class_assign_at_non_child(
                line,
                confirmed_classes=confirmed_classes,
                known_node_ids=known_node_ids,
            )
            if class_names is not None:
                hard_directive_indices.add(idx)
                confirmed_classes.update(class_names)
                continue
        else:
            has_next_root = pos + 1 < len(content_indices) and _has_deeper_child(
                lines,
                content_indices[pos + 1],
                len(lines[content_indices[pos + 1]])
                - len(lines[content_indices[pos + 1]].lstrip()),
                scan.quote_continuations,
            )
            if (
                has_next_root
                and idx in scan.syntax_error_lines
                and (classdef_names is not None or is_style_or_link)
            ):
                hard_directive_indices.add(idx)
                if classdef_names:
                    stripped_classdef_names.update(classdef_names)
                    confirmed_classes.update(classdef_names)
                continue
            if (
                has_next_root
                and classdef_names is not None
                and any(
                    name in broken_inline_classes or name in bottom_class_assign_classes
                    for name in classdef_names
                )
            ):
                hard_directive_indices.add(idx)
                stripped_classdef_names.update(classdef_names)
                confirmed_classes.update(classdef_names)
                continue

        root_idx = idx
        root_indent = indent
        break

    # Pass 1b: classify remaining non-child (indent <= root_indent) directives
    # and syntax-error indented directives to a fixed point so stacked
    # directives at different indents (e.g. col-0 directive followed by an
    # indented directive) do not mask each other as fake children.
    if root_idx is not None and root_indent is not None:
        pass1_changed = True
        while pass1_changed:
            pass1_changed = False
            ignored = scan.quote_continuations | hard_directive_indices
            non_child_class_candidates: list[int] = []
            for idx in content_indices:
                if idx <= root_idx or idx in hard_directive_indices:
                    continue
                line = lines[idx]
                indent = len(line) - len(line.lstrip())
                if _has_deeper_child(lines, idx, indent, ignored):
                    continue
                if indent <= root_indent:
                    classdef_names = _match_any_classdef(line)
                    if classdef_names is not None:
                        hard_directive_indices.add(idx)
                        stripped_classdef_names.update(classdef_names)
                        confirmed_classes.update(classdef_names)
                        pass1_changed = True
                        continue
                    if _is_style_or_linkstyle(line):
                        hard_directive_indices.add(idx)
                        pass1_changed = True
                        continue
                    if _MINDMAP_CLASS_ASSIGN_RE.match(line):
                        non_child_class_candidates.append(idx)
                elif idx in scan.syntax_error_lines:
                    classdef_names = _match_unambiguous_classdef(line)
                    if classdef_names is not None:
                        hard_directive_indices.add(idx)
                        stripped_classdef_names.update(classdef_names)
                        confirmed_classes.update(classdef_names)
                        pass1_changed = True
                    elif _is_style_or_linkstyle(line):
                        hard_directive_indices.add(idx)
                        pass1_changed = True

            for idx in non_child_class_candidates:
                class_names = _match_class_assign_at_non_child(
                    lines[idx],
                    confirmed_classes=confirmed_classes,
                    known_node_ids=known_node_ids,
                )
                if class_names is not None:
                    hard_directive_indices.add(idx)
                    confirmed_classes.update(class_names)
                    pass1_changed = True

    directive_indices = set(hard_directive_indices)
    has_hard_flowchart_error = bool(scan.shaped_inline_class or hard_directive_indices)

    # Pass 2: only when hard flowchart errors exist, strip indented companion
    # directives that explicitly cross-reference confirmed classes or shaped IDs.
    # Re-check non-child directives too in case removing an indented companion
    # exposes a preceding non-child directive with no remaining real children.
    if has_hard_flowchart_error and root_idx is not None and root_indent is not None:
        changed = True
        while changed:
            changed = False
            ignored = scan.quote_continuations | directive_indices
            for idx in range(header_idx + 1, len(lines)):
                if idx == root_idx or idx in directive_indices or idx in scan.quote_continuations:
                    continue
                line = lines[idx]
                stripped = line.strip()
                if not stripped or stripped.startswith("%%") or stripped.startswith("::icon("):
                    continue
                indent = len(line) - len(line.lstrip())
                if _has_deeper_child(lines, idx, indent, ignored):
                    continue

                if indent <= root_indent and idx > root_idx:
                    classdef_names = _match_any_classdef(line)
                    if classdef_names is not None:
                        directive_indices.add(idx)
                        stripped_classdef_names.update(classdef_names)
                        confirmed_classes.update(classdef_names)
                        changed = True
                        continue
                    if _is_style_or_linkstyle(line):
                        directive_indices.add(idx)
                        changed = True
                        continue
                    class_names = _match_class_assign_at_non_child(
                        line,
                        confirmed_classes=confirmed_classes,
                        known_node_ids=known_node_ids,
                    )
                    if class_names is not None:
                        directive_indices.add(idx)
                        confirmed_classes.update(class_names)
                        changed = True
                        continue

                classdef_names = _match_any_classdef(line)
                if classdef_names and any(name in confirmed_classes for name in classdef_names):
                    directive_indices.add(idx)
                    stripped_classdef_names.update(classdef_names)
                    confirmed_classes.update(classdef_names)
                    changed = True
                    continue

                class_match = _MINDMAP_CLASS_ASSIGN_RE.match(line)
                if class_match:
                    class_names = [
                        item.strip() for item in class_match.group("classes").split(",") if item
                    ]
                    if class_names and all(name in confirmed_classes for name in class_names):
                        directive_indices.add(idx)
                        changed = True
                        continue

                style_nodes = _match_unambiguous_style_nodes(line)
                if (
                    style_nodes
                    and scan.shaped_node_ids
                    and all(nid in scan.shaped_node_ids for nid in style_nodes)
                ):
                    directive_indices.add(idx)
                    changed = True
                    continue

                standalone_match = _MINDMAP_STANDALONE_CLASS_RE.match(line)
                if standalone_match and idx > root_idx and stripped_classdef_names:
                    tokens = [
                        token for token in re.split(r"[\s,]+", standalone_match.group(1)) if token
                    ]
                    if tokens and all(token in stripped_classdef_names for token in tokens):
                        directive_indices.add(idx)
                        changed = True

    return _MindmapBodyAnalysis(
        root_idx=root_idx,
        root_indent=root_indent,
        quote_continuations=scan.quote_continuations,
        directive_indices=directive_indices,
        shaped_inline_class=scan.shaped_inline_class,
        confirmed_classes=confirmed_classes,
    )


def sanitize_mermaid_mindmap(code: str) -> str:
    """Strip flowchart-only styling syntax from Mermaid ``mindmap`` diagrams.

    Non-mindmap diagrams (such as ``flowchart`` or ``graph``, where ``classDef``,
    ``class``, ``style``, ``linkStyle``, and inline ``:::class`` are valid) are
    returned unchanged. Parser-valid indented mindmap labels are preserved.
    """
    if not code:
        return code
    lines = code.splitlines()
    header_idx = _find_mindmap_header_index(lines, allow_preamble=True)
    if header_idx is None:
        return code

    body = _analyze_mindmap_body(lines, header_idx)
    changed = False
    cleaned_lines: list[str] = list(lines[: header_idx + 1])

    for idx in range(header_idx + 1, len(lines)):
        line = lines[idx]
        if idx in body.directive_indices:
            changed = True
            continue
        cleaned = _clean_mindmap_line(idx, line, body=body)
        if cleaned != line:
            changed = True
        cleaned_lines.append(cleaned)

    if not changed:
        return code

    while cleaned_lines and not cleaned_lines[-1].strip():
        cleaned_lines.pop()
    result = re.sub(r"\n{3,}", "\n\n", "\n".join(cleaned_lines))
    if code.endswith("\n"):
        return f"{result}\n"
    return result


def _validate_mermaid_mindmap(text: str, *, allow_preamble: bool) -> tuple[bool, str]:
    if text.startswith("```"):
        return False, "Mermaid mindmap output must be raw DSL without a Markdown fence."
    lines = text.splitlines()
    header_idx = _find_mindmap_header_index(lines, allow_preamble=allow_preamble)
    if header_idx is None:
        return False, "Mermaid mindmap output must start with the `mindmap` keyword."

    body = _analyze_mindmap_body(lines, header_idx)
    if body.directive_indices or body.shaped_inline_class:
        return False, _MINDMAP_FLOWCHART_SYNTAX_ERROR
    for idx in range(header_idx + 1, len(lines)):
        if _clean_mindmap_line(idx, lines[idx], body=body) != lines[idx]:
            return False, _MINDMAP_FLOWCHART_SYNTAX_ERROR

    node_lines: list[tuple[str, int]] = []
    for idx in range(header_idx + 1, len(lines)):
        if idx in body.quote_continuations:
            continue
        line = lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        if stripped.startswith("::icon(") or stripped.startswith(":::"):
            if not node_lines:
                return (
                    False,
                    "Mermaid mindmap decorators (::icon, :::class) must appear after a node.",
                )
            continue
        node_lines.append((line, len(line) - len(line.lstrip())))

    if not node_lines:
        return False, "Mermaid mindmap output must contain exactly one non-empty root node."
    first_root_indent = node_lines[0][1]
    if any(indent <= first_root_indent for _, indent in node_lines[1:]):
        return False, "Mermaid mindmap output must contain exactly one non-empty root node."
    if not any(indent > first_root_indent for _, indent in node_lines[1:]):
        return False, "Mermaid mindmap output needs at least one child branch."
    return True, ""


def validate_visualization(code: str, render_type: str) -> tuple[bool, str]:
    """Cheap, deterministic, local render-ability check.

    Returns ``(ok, error)``. When ``ok`` is False, ``error`` is a short,
    LLM-actionable message used to drive a single repair pass — none of these
    failures need an LLM call to *discover*. This replaces the generic LLM
    review for the text render types: only when local validation fails do we
    spend a model call (a targeted repair, not an open-ended review).
    """
    text = (code or "").strip()
    if not text:
        return False, "Generated code is empty."

    if render_type == "svg":
        if "<svg" not in text.lower():
            return False, "SVG must contain a root <svg> element."
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            return False, f"SVG is not well-formed XML: {exc}"
        tag = root.tag.split("}")[-1].lower()
        if tag != "svg":
            return False, f"Root element must be <svg>, found <{tag}>."
        # Case-sensitive: SVG only honors the camelCase ``viewBox``; a
        # lowercase ``viewbox`` is ignored by the browser and collapses the
        # figure, so it must NOT pass validation.
        if "viewBox" not in root.attrib:
            return False, (
                "SVG root is missing a viewBox attribute (must be camelCase "
                "`viewBox`, required for responsive scaling)."
            )
        return True, ""

    if render_type == "chartjs":
        candidate = _strip_outer_fence(text)
        try:
            config = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            return False, (
                "Chart.js config must be strict JSON: double-quoted keys, no "
                "function callbacks, no comments, no trailing commas."
            )
        if not isinstance(config, dict):
            return False, "Chart.js config must be a JSON object."
        missing = [field for field in ("type", "data") if field not in config]
        if missing:
            return False, f"Chart.js config is missing required field(s): {', '.join(missing)}."
        return True, ""

    if render_type == "mermaid":
        if _find_mindmap_header_index(text.splitlines(), allow_preamble=True) is not None:
            return _validate_mermaid_mindmap(text, allow_preamble=True)
        first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        # `---` front-matter and `%%{init}` directives are valid lead-ins.
        if (
            first_line.startswith(_MERMAID_KEYWORDS)
            or first_line.startswith("%%")
            or first_line.startswith("---")
        ):
            return True, ""
        return False, (
            "Mermaid code must start with a valid diagram keyword (graph, "
            "flowchart, sequenceDiagram, classDiagram, stateDiagram-v2, "
            "erDiagram, gantt, mindmap, ...)."
        )

    if render_type == "mindmap":
        return _validate_mermaid_mindmap(text, allow_preamble=False)

    if render_type == "html":
        if is_valid_html_document(text):
            return True, ""
        return False, "Output does not look like a renderable HTML document."

    # Unknown render types are not gated.
    return True, ""


__all__ = [
    "build_fallback_html",
    "extract_code_block",
    "extract_json_object",
    "is_valid_html_document",
    "sanitize_mermaid_mindmap",
    "validate_visualization",
]
