"""Utility helpers for the visualize pipeline."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re

import defusedxml.ElementTree as ET

from deeptutor.agents._shared.json_output import extract_json_object
from deeptutor.agents.visualize.form_validation import validate_form_interactions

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
# support. Because Mermaid's mindmap lexer treats unknown words as ordinary
# node labels when indented under the root, match only unambiguous flowchart
# styling syntax (and never delete labels that carry child branches).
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
_MINDMAP_INLINE_CLASS_RE = re.compile(
    r"^(?P<prefix>\S.*?)"
    r"(?P<classes>(?:\s*(?<!:):::[A-Za-z_][\w-]*(?:(?:[ \t]+|\s*,\s*)[A-Za-z_][\w-]*)*)+)"
    r"(?P<semi>;)?\s*$"
)
_MINDMAP_STANDALONE_CLASS_RE = re.compile(
    r"^\s*(?<!:):::([A-Za-z_][\w-]*(?:(?:[ \t]+|\s*,\s*)[A-Za-z_][\w-]*)*)\s*$"
)
_MINDMAP_SHAPED_NODE_ID_RE = re.compile(
    r"^\s*(?P<id>[\w-]+)\s*(?:\(\(|\(\-|\-\)|\)\)|\{\{|[\(\[\)])"
)
_MINDMAP_SINGLE_TOKEN_NODE_ID_RE = re.compile(r"^\s*(?P<id>[\w-]+)\s*$")
_MINDMAP_SHAPED_QUOTE_OPEN_RE = re.compile(r'(?:\(\(|\(\-|\-\)|\)\)|\{\{|[\(\[\)])"(?P<md>`)?')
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
class _MindmapBodyAnalysis:
    root_idx: int | None
    root_indent: int | None
    declared_classes: set[str]
    known_node_ids: set[str]
    quote_continuations: set[int]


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


def _compute_multiline_quote_continuations(lines: list[str], header_idx: int) -> set[int]:
    """Return line indices that continue a multi-line quoted mindmap node label.

    Mermaid's mindmap lexer only opens a quoted string (``"..."`` or ``"`...`"``)
    immediately after a node-shape opener, not inside plain text such as
    ``5" screen``.
    """
    continuations: set[int] = set()
    close_token: str | None = None
    for idx in range(header_idx + 1, len(lines)):
        line = lines[idx]
        if close_token is not None:
            continuations.add(idx)
            if close_token in line:
                close_token = None
            continue
        stripped = line.lstrip()
        if not stripped or stripped.startswith("%%"):
            continue
        match = _MINDMAP_SHAPED_QUOTE_OPEN_RE.search(line)
        if not match:
            continue
        token = '`"' if match.group("md") else '"'
        rest = line[match.end() :]
        if token not in rest and any(token in later for later in lines[idx + 1 :]):
            close_token = token
    return continuations


def _has_deeper_child(
    lines: list[str], index: int, indent: int, quote_continuations: set[int]
) -> bool:
    """Return True when the next non-comment line is indented deeper than *indent*."""
    for idx in range(index + 1, len(lines)):
        if idx in quote_continuations:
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


def _is_unambiguous_style(line: str) -> bool:
    """Return True for a valid flowchart ``style <nodes> <css>`` directive."""
    match = _MINDMAP_STYLE_RE.match(line)
    return bool(match and _is_css_declaration_list(match.group("spec")))


def _ends_with_mindmap_shape_close(prefix: str) -> bool:
    """Return True when *prefix* ends with a Mermaid mindmap node-shape closing token."""
    stripped = prefix.rstrip()
    if not stripped:
        return False
    if stripped.endswith(("]", ")", "}}")):
        return True
    # Cloud: id)text(  or  Bang: id))text((
    if stripped.endswith("((") and "))" in stripped[:-2]:
        return True
    if stripped.endswith("(") and not stripped.endswith("((") and ")" in stripped[:-1]:
        return True
    return False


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


def _strip_inline_mindmap_class(line: str, *, declared_classes: set[str]) -> str:
    """Remove flowchart-style inline ``:::class`` annotations from a mindmap node line.

    Shaped nodes (ending in ``]``, ``)``, ``}}``, etc.) always fail Mermaid's
    mindmap parser when followed by ``:::class``, so those suffixes are always
    stripped. Plain unshaped nodes parse ``:::`` as ordinary label text, so
    they are only stripped when every trailing token matches a class declared
    by an unambiguous ``classDef`` in the same diagram.
    """
    stripped = line.lstrip()
    if not stripped or stripped.startswith("%%") or _MINDMAP_STANDALONE_CLASS_RE.match(line):
        return line
    body, comment = _split_trailing_comment(stripped)
    match = _MINDMAP_INLINE_CLASS_RE.match(body)
    if not match:
        return line
    prefix = match.group("prefix").rstrip()
    if not _ends_with_mindmap_shape_close(prefix):
        tokens = _extract_inline_class_tokens(match.group("classes"))
        if (
            not tokens
            or not declared_classes
            or not all(token in declared_classes for token in tokens)
        ):
            return line
    leading = line[: len(line) - len(stripped)]
    return f"{leading}{prefix}{comment}"


def _analyze_mindmap_body(lines: list[str], header_idx: int) -> _MindmapBodyAnalysis:
    """Inspect mindmap body lines for root position, ``classDef`` names, and node IDs."""
    quote_continuations = _compute_multiline_quote_continuations(lines, header_idx)

    declared_classes: set[str] = set()
    for idx in range(header_idx + 1, len(lines)):
        if idx in quote_continuations:
            continue
        classes = _match_unambiguous_classdef(lines[idx])
        if classes:
            declared_classes.update(classes)

    root_idx: int | None = None
    root_indent: int | None = None
    for idx in range(header_idx + 1, len(lines)):
        if idx in quote_continuations:
            continue
        line = lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        indent = len(line) - len(line.lstrip())
        if (
            _match_unambiguous_classdef(line) is not None
            or (
                _match_empty_classdef_semi(line) is not None
                and not _has_deeper_child(lines, idx, indent, quote_continuations)
            )
            or _is_unambiguous_linkstyle(line)
            or _is_unambiguous_style(line)
            or _MINDMAP_STANDALONE_CLASS_RE.match(line)
            or stripped.startswith("::icon(")
        ):
            continue
        class_match = _MINDMAP_CLASS_ASSIGN_RE.match(line)
        if class_match:
            class_names = [item.strip() for item in class_match.group("classes").split(",")]
            if not _has_deeper_child(lines, idx, indent, quote_continuations) and (
                class_match.group("semi") or any(name in declared_classes for name in class_names)
            ):
                continue
        root_idx = idx
        root_indent = indent
        break

    for idx in range(header_idx + 1, len(lines)):
        if idx in quote_continuations or idx == root_idx:
            continue
        line = lines[idx]
        empty_classes = _match_empty_classdef_semi(line)
        if not empty_classes:
            continue
        indent = len(line) - len(line.lstrip())
        if (root_idx is not None and idx < root_idx) or (
            root_indent is not None
            and indent <= root_indent
            and not _has_deeper_child(lines, idx, indent, quote_continuations)
        ):
            declared_classes.update(empty_classes)

    known_node_ids: set[str] = set()
    for idx in range(header_idx + 1, len(lines)):
        if idx in quote_continuations:
            continue
        line = lines[idx]
        stripped = line.strip()
        if (
            not stripped
            or stripped.startswith("%%")
            or stripped.startswith("::icon(")
            or _MINDMAP_STANDALONE_CLASS_RE.match(line)
            or _match_unambiguous_classdef(line) is not None
            or _is_unambiguous_linkstyle(line)
            or _is_unambiguous_style(line)
        ):
            continue
        shaped = _MINDMAP_SHAPED_NODE_ID_RE.match(line)
        if shaped:
            known_node_ids.add(shaped.group("id"))
            continue
        cleaned_node = _strip_inline_mindmap_class(line, declared_classes=declared_classes)
        single = _MINDMAP_SINGLE_TOKEN_NODE_ID_RE.match(cleaned_node)
        if single:
            known_node_ids.add(single.group("id"))

    return _MindmapBodyAnalysis(
        root_idx=root_idx,
        root_indent=root_indent,
        declared_classes=declared_classes,
        known_node_ids=known_node_ids,
        quote_continuations=quote_continuations,
    )


def _is_mindmap_flowchart_directive(
    lines: list[str],
    index: int,
    *,
    body: _MindmapBodyAnalysis,
) -> bool:
    """Return True when ``lines[index]`` is an unambiguous flowchart styling directive."""
    if index in body.quote_continuations:
        return False
    line = lines[index]
    stripped = line.strip()
    if not stripped or stripped.startswith("%%"):
        return False

    indent = len(line) - len(line.lstrip())
    has_children_in_tree = (
        body.root_idx is not None
        and index >= body.root_idx
        and _has_deeper_child(lines, index, indent, body.quote_continuations)
    )
    if has_children_in_tree:
        return False

    if (
        _match_unambiguous_classdef(line) is not None
        or _is_unambiguous_linkstyle(line)
        or _is_unambiguous_style(line)
    ):
        return True

    at_or_above_root = (body.root_idx is not None and index < body.root_idx) or (
        body.root_indent is not None and indent <= body.root_indent
    )
    if _match_empty_classdef_semi(line) is not None and index != body.root_idx and at_or_above_root:
        return True

    class_match = _MINDMAP_CLASS_ASSIGN_RE.match(line)
    if class_match and index != body.root_idx:
        node_ids = [item.strip() for item in class_match.group("nodes").split(",")]
        class_names = [item.strip() for item in class_match.group("classes").split(",")]
        has_semi = bool(class_match.group("semi"))
        uses_declared = any(name in body.declared_classes for name in class_names)
        targets_known = bool(node_ids) and all(nid in body.known_node_ids for nid in node_ids)
        if uses_declared:
            return True
        if at_or_above_root and (
            has_semi or targets_known or len(node_ids) > 1 or len(class_names) > 1
        ):
            return True
        if targets_known and (has_semi or len(node_ids) > 1 or len(class_names) > 1):
            return True

    standalone_match = _MINDMAP_STANDALONE_CLASS_RE.match(line)
    if standalone_match and body.declared_classes:
        tokens = [token for token in re.split(r"[\s,]+", standalone_match.group(1)) if token]
        if tokens and all(token in body.declared_classes for token in tokens):
            return True
    return False


def sanitize_mermaid_mindmap(code: str) -> str:
    """Strip flowchart-only styling syntax from Mermaid ``mindmap`` diagrams.

    Non-mindmap diagrams (such as ``flowchart`` or ``graph``, where ``classDef``,
    ``class``, ``style``, ``linkStyle``, and inline ``:::class`` are valid) are
    returned unchanged.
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
        if _is_mindmap_flowchart_directive(lines, idx, body=body):
            changed = True
            continue
        cleaned = (
            line
            if idx in body.quote_continuations
            else _strip_inline_mindmap_class(line, declared_classes=body.declared_classes)
        )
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
    for idx in range(header_idx + 1, len(lines)):
        line = lines[idx]
        if _is_mindmap_flowchart_directive(lines, idx, body=body):
            return False, _MINDMAP_FLOWCHART_SYNTAX_ERROR
        if (
            idx not in body.quote_continuations
            and _strip_inline_mindmap_class(line, declared_classes=body.declared_classes) != line
        ):
            return False, _MINDMAP_FLOWCHART_SYNTAX_ERROR

    node_lines: list[tuple[str, int]] = []
    for idx in range(header_idx + 1, len(lines)):
        if idx in body.quote_continuations:
            continue
        line = lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        if stripped.startswith("::icon(") or _MINDMAP_STANDALONE_CLASS_RE.match(line):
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
        if not is_valid_html_document(text):
            return False, "Output does not look like a renderable HTML document."
        lowered = text.lower()
        if "<form" in lowered and "submit" in lowered:
            return validate_form_interactions(text)
        return True, ""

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
