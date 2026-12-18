"""Utility helpers for the visualize pipeline."""

from __future__ import annotations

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
# support. When emitted inside a ``mindmap`` diagram, Mermaid either parses
# them as extra root nodes ("There can be only one root") or fails with a
# syntax error ("Expecting 'SPACELINE'").
_MINDMAP_HEADER_RE = re.compile(r"^mindmap(?:\s*%%.*)?$")
_MINDMAP_CLASSDEF_RE = re.compile(r"^\s*classDef\s+([\w-]+)(?:\s|;|$)", re.IGNORECASE)
_MINDMAP_LINKSTYLE_RE = re.compile(r"^\s*linkStyle\s+\S+", re.IGNORECASE)
_MINDMAP_STYLE_CSS_RE = re.compile(r"^\s*style\s+[\w-]+(?:\s*,\s*[\w-]+)*\s+[A-Za-z-]+\s*:\s*\S")
_MINDMAP_STYLE_ANY_RE = re.compile(r"^\s*style\s+[\w-]+\s+\S+")
_MINDMAP_CLASS_ASSIGN_RE = re.compile(
    r"^\s*class\s+(?P<nodes>[\w-]+(?:\s*,\s*[\w-]+)*)\s+"
    r"(?P<classes>[A-Za-z_][\w-]*(?:\s*,\s*[A-Za-z_][\w-]*)*)"
    r"(?P<semi>;)?(?:\s*%%.*)?\s*$"
)
_MINDMAP_INLINE_CLASS_RE = re.compile(
    r"^(?P<prefix>\S.*?)"
    r"(?:\s*(?<!:):::[A-Za-z_][\w-]*(?:(?:[ \t]+|\s*,\s*)[A-Za-z_][\w-]*)*)+"
    r";?\s*$"
)
_MINDMAP_STANDALONE_CLASS_RE = re.compile(
    r"^\s*(?<!:):::([A-Za-z_][\w-]*(?:[ \t]+[A-Za-z_][\w-]*)*)\s*$"
)
_MINDMAP_FLOWCHART_SYNTAX_ERROR = (
    "Mermaid mindmap does not support flowchart styling directives "
    "(classDef, class, style, linkStyle) or inline :::class annotations."
)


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


def _has_deeper_child(lines: list[str], index: int, indent: int) -> bool:
    """Return True when the next non-comment line is indented deeper than *indent*."""
    for candidate in lines[index + 1 :]:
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


def _strip_inline_mindmap_class(line: str) -> str:
    """Remove flowchart-style inline ``:::class`` annotations from a mindmap node line."""
    stripped = line.lstrip()
    if not stripped or stripped.startswith("%%") or _MINDMAP_STANDALONE_CLASS_RE.match(line):
        return line
    body, comment = _split_trailing_comment(stripped)
    match = _MINDMAP_INLINE_CLASS_RE.match(body)
    if not match:
        return line
    leading = line[: len(line) - len(stripped)]
    return f"{leading}{match.group('prefix').rstrip()}{comment}"


def _analyze_mindmap_body(
    lines: list[str], header_idx: int
) -> tuple[int | None, int | None, set[str]]:
    """Inspect mindmap body lines to find root index/indent and ``classDef`` names."""
    declared_classes: set[str] = set()
    for line in lines[header_idx + 1 :]:
        match = _MINDMAP_CLASSDEF_RE.match(line)
        if match:
            declared_classes.add(match.group(1))

    root_idx: int | None = None
    root_indent: int | None = None
    for idx in range(header_idx + 1, len(lines)):
        line = lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        if (
            _MINDMAP_CLASSDEF_RE.match(line)
            or _MINDMAP_LINKSTYLE_RE.match(line)
            or _MINDMAP_STYLE_CSS_RE.match(line)
            or _MINDMAP_STANDALONE_CLASS_RE.match(line)
            or stripped.startswith("::icon(")
        ):
            continue
        class_match = _MINDMAP_CLASS_ASSIGN_RE.match(line)
        if class_match:
            node_ids = [item.strip() for item in class_match.group("nodes").split(",")]
            class_names = [item.strip() for item in class_match.group("classes").split(",")]
            if (
                class_match.group("semi")
                or len(node_ids) > 1
                or len(class_names) > 1
                or any(name in declared_classes for name in class_names)
            ):
                continue
        root_idx = idx
        root_indent = len(line) - len(line.lstrip())
        break
    return root_idx, root_indent, declared_classes


def _is_mindmap_flowchart_directive(
    lines: list[str],
    index: int,
    *,
    root_idx: int | None,
    root_indent: int | None,
    declared_classes: set[str],
) -> bool:
    """Return True when ``lines[index]`` is a flowchart styling directive in a mindmap."""
    line = lines[index]
    stripped = line.strip()
    if not stripped or stripped.startswith("%%"):
        return False
    if (
        _MINDMAP_CLASSDEF_RE.match(line)
        or _MINDMAP_LINKSTYLE_RE.match(line)
        or _MINDMAP_STYLE_CSS_RE.match(line)
    ):
        return True
    indent = len(line) - len(line.lstrip())
    if (
        root_indent is not None
        and index != root_idx
        and indent <= root_indent
        and not _has_deeper_child(lines, index, indent)
        and _MINDMAP_STYLE_ANY_RE.match(line)
    ):
        return True
    class_match = _MINDMAP_CLASS_ASSIGN_RE.match(line)
    if class_match and index != root_idx and not _has_deeper_child(lines, index, indent):
        node_ids = [item.strip() for item in class_match.group("nodes").split(",")]
        class_names = [item.strip() for item in class_match.group("classes").split(",")]
        if (
            (root_indent is not None and indent <= root_indent)
            or class_match.group("semi")
            or len(node_ids) > 1
            or len(class_names) > 1
            or any(name in declared_classes for name in class_names)
        ):
            return True
    standalone_match = _MINDMAP_STANDALONE_CLASS_RE.match(line)
    if standalone_match and declared_classes:
        tokens = standalone_match.group(1).split()
        if tokens and all(token in declared_classes for token in tokens):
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

    root_idx, root_indent, declared_classes = _analyze_mindmap_body(lines, header_idx)
    changed = False
    cleaned_lines: list[str] = list(lines[: header_idx + 1])

    for idx in range(header_idx + 1, len(lines)):
        line = lines[idx]
        if _is_mindmap_flowchart_directive(
            lines,
            idx,
            root_idx=root_idx,
            root_indent=root_indent,
            declared_classes=declared_classes,
        ):
            changed = True
            continue
        cleaned = _strip_inline_mindmap_class(line)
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

    root_idx, root_indent, declared_classes = _analyze_mindmap_body(lines, header_idx)
    for idx in range(header_idx + 1, len(lines)):
        line = lines[idx]
        if _is_mindmap_flowchart_directive(
            lines,
            idx,
            root_idx=root_idx,
            root_indent=root_indent,
            declared_classes=declared_classes,
        ):
            return False, _MINDMAP_FLOWCHART_SYNTAX_ERROR
        if _strip_inline_mindmap_class(line) != line:
            return False, _MINDMAP_FLOWCHART_SYNTAX_ERROR

    node_lines: list[tuple[str, int]] = []
    for line in lines[header_idx + 1 :]:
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
