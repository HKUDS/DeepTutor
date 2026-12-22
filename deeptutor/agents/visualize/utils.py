"""Utility helpers for the visualize pipeline."""

from __future__ import annotations

from collections import defaultdict
from html.parser import HTMLParser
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


class _FormSubmissionCheck(HTMLParser):
    """Flag common submit-only controls without executing generated scripts."""

    _text_types = {
        "",
        "text",
        "search",
        "email",
        "url",
        "tel",
        "password",
        "number",
        "date",
        "month",
        "week",
        "time",
        "datetime-local",
    }

    # shortcut: only literal DOM lookups and direct bindings. Use browser tests for dynamic JS.
    _lookup = (
        r"""document\s*\.\s*(?:(?:getElementById\(\s*['"]|querySelector\(\s*['"]#)"""
        r"""(?P<id>[^'"\s]+)|querySelector\(\s*['"](?P<tag>form|input|button|select|textarea|[\w-]*\.[\w-]+))['"]\s*\)"""
    )
    _events = "submit|click|input|change|keydown|keyup|keypress"
    # Consume comments and strings before looking for statements inside them.
    _binding = re.compile(
        r"""//[^\n]*|/\*[\s\S]*?\*/|"""
        r"""`(?:\\[\s\S]|[^`\\])*`|'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|"""
        r"""(?:^|[;{}])[ \t]*(?:(?:const|let|var)\s+(?P<alias>[\w$]+)\s*=\s*)?"""
        rf"""(?:{_lookup}|(?P<variable>document\s*\.\s*(?:body|documentElement)|[\w$]+))"""
        rf"""(?:\s*\.\s*(?:on(?P<event>{_events})\s*=(?!=)|"""
        rf"""addEventListener\s*\(\s*['"](?P<listener>{_events})['"]\s*,))?""",
        re.MULTILINE,
    )

    _inline = {"on" + event for event in _events.split("|")}
    _cleared = re.compile(r"\s*(?:null|undefined)[ \t]*(?:;|\r|\n|$)")
    _void = set("area base br col embed hr img input link meta param source track wbr".split())
    # Compare direct callbacks after an optional wrapper and cancellation statement.
    _prefix = re.compile(
        r"\s*(?:(?:(?:\w+|\(\s*\w*\s*\))\s*=>|function\s*\(\s*\w*\s*\))\s*(?P<block>\{)?\s*)?"
        r"(?:\w+\.preventDefault\(\)[ \t]*)?"
    )
    _cancelled = re.compile(r"\s*(?:(?:return\s+)?false\s*;?\s*)?(?=[});]|$)")
    _forwards_submit = re.compile(
        rf"\s*(?:return\s+)?(?:{_lookup}|[\w$]+(?:\[\d+\])?)"
        r"(?:\s*\.\s*[\w$]+(?:\[\d+\])?)*\s*\.\s*(?:requestSubmit|submit)\s*\([^()]*\)\s*"
    )
    _action = re.compile(r"\s*(?:return\s+)?(?!function\b)([\w$]+)[ \t]*(?=\(|;|\)|\r|\n|$)")

    def __init__(self) -> None:
        super().__init__()
        self.form_id: str | None = None
        self.in_script = False
        self.in_textarea = False
        self.template_depth = 0
        self.scripts: list[str] = []
        self.parents: list[tuple[str, str | None, bool]] = []
        self.pending_legend_depth: int | None = None
        self.form_paths: dict[str, set[str]] = {}
        self.live_inputs: dict[str, list[set[str]]] = defaultdict(list)
        self.text_inputs: dict[str, list[set[str]]] = defaultdict(list)
        self.controls: dict[str, list[tuple[set[str], bool]]] = defaultdict(list)
        self.listeners: dict[str, dict[str, set[str | None]]] = defaultdict(
            lambda: defaultdict(set)
        )
        self.properties: dict[tuple[str, str], str | None] = {}
        self.buttons: dict[str, list[tuple[str, set[str]]]] = defaultdict(list)
        self.first: dict[str, str] = {}
        self.standalone_buttons: set[str] = set()
        self.aliases: dict[str, str] = {}

    def _record_handler(
        self, target: str, event: str, code: str, pos: int = 0, *, listener: bool = False
    ) -> None:
        if pos and not listener and self._cleared.match(code, pos):
            self.properties.pop((event, target), None)
            return
        cancelled = False
        statements = pos == 0
        prefix = self._prefix.match(code, pos)
        if prefix:
            # A semicolon ends a concise arrow, but can separate inline statements.
            statements = statements or bool(prefix["block"])
            pos = prefix.end()
            if not statements and code.startswith(("\n", "\r"), pos) and event == "submit":
                cancelled = True
            if statements and code.startswith(";", pos):
                pos += 1
        if event == "click":
            # A forwarding call can be followed by independent local grading.
            end = pos
            if forward := self._forwards_submit.match(code, pos):
                end = forward.end()
                if statements and code.startswith(";", end):
                    end += 1
            if self._cancelled.match(code, end):
                if not listener:
                    self.properties.pop((event, target), None)
                return
        action = self._action.match(code, pos)
        name = action[1] if action else None
        # An empty callback means cancellation only. None denotes an unknown action.
        if event == "submit" and (cancelled or self._cancelled.match(code, pos)):
            name = ""
        if listener:
            self.listeners[event][target].add(name)
        else:
            self.properties[event, target] = name

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Older HTMLParser versions report nested tags inside textarea source examples.
        if self.in_textarea:
            return
        if tag == "template":
            self.template_depth += 1
        if self.template_depth:
            return
        self.in_textarea = tag == "textarea"
        attr = dict(attrs)
        kind = (attr.get("type") or "").lower()
        if tag == "script":
            self.in_script = kind in ("", "module", "text/javascript", "application/javascript")
            return

        element = attr.get("id")
        events = {key[2:]: value for key, value in attrs if value and key in self._inline}
        if tag in ("form", "input", "button", "select", "textarea") or events or attr.get("class"):
            element = element or f"{tag} at {self.getpos()}"
            self.first.setdefault(tag, element)
            for token in (attr.get("class") or "").split():
                self.first.setdefault("." + token, element)
                self.first.setdefault(tag + "." + token, element)
            for event, handler in events.items():
                self._record_handler(element, event, handler)
            if tag == "form":
                self.form_id = element
                self.form_paths[element] = {node for _, node, _ in self.parents if node} | {element}

        depth = len(self.parents)
        blocked = bool(self.parents and self.parents[-1][2])
        # A disabled fieldset exempts the descendants of its first direct legend.
        if tag == "legend" and depth == self.pending_legend_depth:
            self.pending_legend_depth = None
            blocked = False
        blocked = blocked or "hidden" in attr or "inert" in attr
        if tag == "fieldset" and "disabled" in attr and not blocked:
            self.pending_legend_depth = depth + 1
            blocked = True
        if tag not in self._void:
            self.parents.append((tag, element, blocked))
        owner = attr.get("form", self.form_id)
        if not element or tag not in ("input", "button", "select", "textarea"):
            return
        available = not blocked and "disabled" not in attr
        if owner is None:
            if available and (tag == "button" or (tag == "input" and kind == "button")):
                self.standalone_buttons.add(element)
            return
        # form= determines ownership, but events bubble through the actual ancestors.
        path = {node for _, node, _ in self.parents if node}
        path.add(element)
        if tag in ("select", "textarea") or (
            tag == "input" and kind not in ("button", "submit", "reset", "image", "hidden")
        ):
            if available:
                self.live_inputs[owner].append(path)
        if tag == "input" and kind in self._text_types:
            self.text_inputs[owner].append(path)
        elif kind == "button" and available:
            self.buttons[owner].append((element, path - {element}))
        elif kind in ("submit", "image") or (tag == "button" and not kind):
            self.controls[owner].append((path, blocked))

    def handle_endtag(self, tag: str) -> None:
        if self.in_textarea and tag != "textarea":
            return
        if self.template_depth:
            if tag == "template":
                self.template_depth -= 1
            return
        if tag == "textarea":
            self.in_textarea = False
        elif tag == "form":
            self.form_id = None
        elif tag == "script":
            self.in_script = False
            return
        for i in range(len(self.parents) - 1, -1, -1):
            if self.parents[i][0] == tag:
                if self.pending_legend_depth is not None and self.pending_legend_depth > i:
                    self.pending_legend_depth = None
                del self.parents[i:]
                break

    def handle_data(self, data: str) -> None:
        if self.in_script:
            self.scripts.append(data)

    def _read_bindings(self, data: str) -> None:
        for match in self._binding.finditer(data):
            lookup = match["id"] or self.first.get(match["tag"])
            if match["alias"] and lookup:
                self.aliases[match["alias"]] = lookup
            elif event := match["event"] or match["listener"]:
                name = match["variable"]
                target = lookup or self.aliases.get(name, name)
                if target:
                    self._record_handler(
                        target, event, data, match.end(), listener=bool(match["listener"])
                    )

    def relies_on_submit(self) -> bool:
        # Module scripts can refer to elements declared later in the document.
        for script in self.scripts:
            self._read_bindings(script)
        # Property assignments replace one another, while listeners accumulate.
        for (event, target), callback in self.properties.items():
            self.listeners[event][target].add(callback)
        clicks = self.listeners["click"]
        submits = self.listeners["submit"]
        roots = {"document", "document.body", "document.documentElement", "window"}
        delegated_click = not roots.isdisjoint(clicks)
        standalone_actions = {
            action
            for button in self.standalone_buttons
            for action in clicks.get(button, set())
            if action
        }
        for owner, path in self.form_paths.items():
            # Submit bubbles from the form, even when its submitter lives outside it.
            handlers = (path | roots) & submits.keys()
            if not handlers:
                continue
            actions = {name for node in handlers for name in submits[node] if name != ""}
            inputs = self.text_inputs[owner]
            live = {
                name
                for nodes in (self.live_inputs[owner] if self.controls[owner] else inputs)
                for node in nodes | roots
                for event in ("input", "change")
                for name in self.listeners[event].get(node, ())
            }
            if self.controls[owner]:
                if delegated_click or (not actions and live):
                    continue
                # A hidden default submitter need not handle clicks when a local button does.
                local_click = not actions and any(
                    button in clicks or not ancestors.isdisjoint(clicks)
                    for button, ancestors in self.buttons[owner]
                )
                if any(
                    nodes.isdisjoint(clicks) and not (blocked and local_click)
                    for nodes, blocked in self.controls[owner]
                ):
                    return True
            elif actions and len(inputs) == 1:
                # A separate grading button can share the Enter handler. A hint cannot.
                if any(
                    not (inputs[0] | roots).isdisjoint(self.listeners[event])
                    for event in ("keydown", "keyup", "keypress")
                ):
                    continue
                alternatives = standalone_actions | live
                for button, ancestors in self.buttons[owner]:
                    if delegated_click or not ancestors.isdisjoint(clicks):
                        break
                    alternatives.update(clicks.get(button, ()))
                else:
                    if not actions.issubset(alternatives - {None}):
                        return True
        return False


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
        if text.startswith("```"):
            return False, "Mermaid mindmap output must be raw DSL without a Markdown fence."
        lines = [
            (line, len(line) - len(line.lstrip()))
            for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("%%")
        ]
        if not lines or lines[0][0].strip() != "mindmap":
            return False, "Mermaid mindmap output must start with the `mindmap` keyword."
        if len(lines) < 2:
            return False, "Mermaid mindmap output must contain exactly one non-empty root node."
        root_indent = lines[1][1]
        if any(indent <= root_indent for _, indent in lines[2:]):
            return False, "Mermaid mindmap output must contain exactly one non-empty root node."
        if not any(indent > root_indent for _, indent in lines[2:]):
            return False, "Mermaid mindmap output needs at least one child branch."
        return True, ""

    if render_type == "html":
        if not is_valid_html_document(text):
            return False, "Output does not look like a renderable HTML document."
        lowered = text.lower()
        if "<form" in lowered and "submit" in lowered:
            check = _FormSubmissionCheck()
            check.feed(text)
            check.close()
            if check.relies_on_submit():
                return (
                    False,
                    "The preview blocks form submission before submit handlers run. "
                    'Use <button type="button"> with a click handler for local actions',
                )
        return True, ""

    # Unknown render types are not gated.
    return True, ""


__all__ = [
    "build_fallback_html",
    "extract_code_block",
    "extract_json_object",
    "is_valid_html_document",
    "validate_visualization",
]
