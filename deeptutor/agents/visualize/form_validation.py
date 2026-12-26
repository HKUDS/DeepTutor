"""Static checks for local quiz interactions in script-only previews."""

from collections import defaultdict
from html.parser import HTMLParser
import re
from typing import NamedTuple


class _Control(NamedTuple):
    node: str
    role: str
    available: bool


class _FormLimit(Exception):
    pass


class _FormSubmissionCheck(HTMLParser):
    """Flag common submit-only controls without executing generated scripts."""

    _max_depth = 128
    # Unknown input types fall back to text in HTML.
    _non_text = {"checkbox", "radio", "file", "range", "color"}

    # shortcut: only literal DOM lookups and direct bindings. Use browser tests for dynamic JS.
    _lookup = (
        r"document\s*\.\s*(?:forms\s*\[\s*(?P<index>\d+)\s*\]|"
        r"""(?:(?:getElementById\s*\(\s*['"]|querySelector\s*\(\s*['"]#)(?P<id>[^'"\s]+)"""
        r"""|querySelector\s*\(\s*['"](?P<tag>form|input|button|select|textarea|[\w-]*\.[\w-]+))['"]\s*\))"""
    )
    _events = "submit|click|input|change|keydown|keyup|keypress"
    # Consume comments and strings before looking for statements inside them.
    _strings = r'''`(?:\\[\s\S]|[^`\\])*`|'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"'''

    _tokens = re.compile(_strings + r"|(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)")
    _binding = re.compile(
        _strings + "|"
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
        r"\s*(?:(?:async\s+)?(?P<wrapper>(?:\w+|\(\s*\w*\s*\))\s*=>|function(?:\s+[\w$]+)?\s*\(\s*\w*\s*\))\s*(?P<block>\{)?\s*)?"
        r"(?:\w+\.preventDefault\(\)[ \t]*)?"
    )
    _cancelled = re.compile(r"\s*(?:(?:return\s+)?false\s*;?\s*)?(?P<end>[});,]|$)")
    _forwards_submit = re.compile(
        rf"\s*(?:return\s+)?(?:{_lookup}|[\w$]+(?:\[\d+\])?)"
        r"(?:\s*\.\s*[\w$]+(?:\[\d+\])?)*\s*\.\s*(?:requestSubmit|submit)\s*\([^()]*\)\s*"
    )
    _reference = re.compile(r"\s*([\w$]+)\s*(?=[;,)\r\n]|$)")
    _call = re.compile(r"\b([\w$]+(?:\s*\.\s*[\w$]+)*)\s*\(")
    _roots = ("document", "document.body", "document.documentElement", "window")

    def __init__(self) -> None:
        super().__init__()
        self.form_id: str | None = None
        self.in_script = False
        self.in_textarea = False
        self.template_depth = 0
        self.scripts: list[str] = []
        self.parents: list[tuple[str, str | None, bool]] = []
        self.pending_legend_depth: int | None = None
        self.forms: list[str] = []
        self.remaining_work = 250_000
        self.parent: dict[str, str | None] = {}
        self.controls: dict[str, list[_Control]] = defaultdict(list)
        self.listeners: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.properties: dict[tuple[str, str], set[str]] = {}
        self.first: dict[str, str] = {}
        self.aliases: dict[str, str] = {}
        self.standalone_buttons: set[str] = set()

    def _charge(self, units: int) -> None:
        # Bound repeated handler scans and fan-out from shared ancestor listeners.
        self.remaining_work -= units
        if self.remaining_work < 0:
            raise _FormLimit

    def _strip_comments(self, source: str) -> str:
        return self._tokens.sub(lambda m: " " if m["comment"] else m[0], source)

    _boundary = re.compile(_strings + r"|[(){}\[\];,\r\n]")

    def _handler_body(self, code: str, start: int, block: bool) -> str:
        # Stop at the matching brace or the end of a concise expression.
        depth = 0
        end = min(len(code), start + self.remaining_work + 1)
        for token in self._boundary.finditer(code, start, end):
            if token[0] in ("{", "(", "["):
                depth += 1
            elif token[0] in ("}", ")", "]"):
                if not depth:
                    end = token.start()
                    break
                depth -= 1
            elif not block and not depth and token[0] in (";", ",", "\n", "\r"):
                end = token.start()
                break
        return code[start:end]

    def _record_handler(
        self, target: str, event: str, code: str, pos: int = 0, *, listener: bool = False
    ) -> None:
        key = event, target
        if pos and not listener and self._cleared.match(code, pos):
            self.properties.pop(key, None)
            return
        prefix = self._prefix.match(code, pos)
        assert prefix
        start = prefix.end()
        block = bool(prefix["block"])
        if (not pos or block) and code.startswith(";", start):
            start += 1
        fragment = self._handler_body(code, start, block) if pos else code[start:]
        self._charge(len(fragment))
        empty = self._cancelled.match(fragment)
        if empty and (listener or empty["end"] != ","):
            actions = set()
        elif pos and not prefix["wrapper"] and (reference := self._reference.match(fragment)):
            actions = {reference[1]}
        else:
            actions = set()
            if forward := self._forwards_submit.match(fragment):
                actions.add("<forward>")
                if forward["id"]:
                    actions.add(f"<forward:{forward['id']}>")
                elif forward["index"] is not None:
                    actions.add(f"<selector:forms[{forward['index']}]>")
                elif forward["tag"]:
                    actions.add(f"<selector:{forward['tag']}>")
                elif target_form := re.match(r"\s*(?:return\s+)?([\w$]+)\s*\.", fragment):
                    actions.add(f"<variable:{target_form[1]}>")
                fragment = fragment[forward.end() :]
            for call in self._call.findall(self._tokens.sub(" ", fragment)):
                name = re.sub(r"\s+", "", call)
                if name.endswith((".requestSubmit", ".submit")):
                    actions.add("<forward>")
                    actions.add("<variable:" + name.rsplit(".", 1)[0] + ">")
                elif name.split(".")[-1] not in {
                    "if",
                    "preventDefault",
                    "reportValidity",
                    "checkValidity",
                    "getElementById",
                    "querySelector",
                }:
                    actions.add(name)
            if not actions:
                actions = {"<unknown>"}
        if listener:
            self.listeners[key].update(actions)
        else:
            self.properties[key] = actions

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
                self._record_handler(element, event, self._strip_comments(handler))
            if tag == "form":
                self.form_id = element
                self.first[f"forms[{len(self.forms)}]"] = element
                self.forms.append(element)

        depth = len(self.parents)
        if depth >= self._max_depth:
            raise _FormLimit
        if element:
            self.parent[element] = next(
                (node for _, node, _ in reversed(self.parents) if node), None
            )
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
        if tag == "button" and kind not in ("button", "reset"):
            kind = "submit"
        if kind in ("submit", "image"):
            role = "submit"
        elif kind == "button":
            role = "button"
        elif tag == "input" and kind in ("radio", "checkbox"):
            role = "choice"
        elif kind in ("reset", "hidden"):
            return
        else:
            role = "text" if tag == "input" and kind not in self._non_text else "input"
            if tag == "textarea" or role == "text":
                available = available and "readonly" not in attr
        self.controls[owner].append(_Control(element, role, available))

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
            if match["index"] is not None:
                lookup = self.first.get(f"forms[{match['index']}]")
            if match["alias"] and lookup:
                self.aliases[match["alias"]] = lookup
            elif event := match["event"] or match["listener"]:
                name = match["variable"]
                target = lookup or self.aliases.get(name, name)
                if target:
                    self._record_handler(
                        target, event, data, match.end(), listener=bool(match["listener"])
                    )

    def _actions(self, node: str, *events: str) -> set[str]:
        # Ownership comes from form=, propagation follows the DOM parent links.
        actions: set[str] = set()
        for target in self._ancestors(node):
            for event in events:
                callbacks = self.listeners.get((event, target), ())
                self._charge(1 + len(callbacks))
                actions.update(callbacks)
        return actions

    def relies_on_submit(self) -> bool:
        for script in self.scripts:
            self._read_bindings(self._strip_comments(script))
        for key, actions in self.properties.items():
            self.listeners[key].update(actions)
        standalone = set()
        forwarding_only = set()
        for button in self.standalone_buttons:
            click = self._actions(button, "click")
            independent = self._independent(click)
            standalone.update(independent)
            if "<forward>" in click and not independent:
                forwarding_only.update(self._forward_targets(click))
        for form in self.forms:
            if self._requires_submit(form, standalone, form in forwarding_only):
                return True
        return False

    def _forward_targets(self, actions: set[str]) -> set[str]:
        # Inline handlers may refer to aliases defined by a later script.
        targets = set()
        for action in actions:
            if action.startswith("<selector:"):
                target = self.first.get(action[len("<selector:") : -1])
            elif action.startswith("<variable:"):
                name = action[len("<variable:") : -1]
                target = self.aliases.get(name, name)
            elif action.startswith("<forward:"):
                target = action[len("<forward:") : -1]
            else:
                continue
            if target:
                targets.add(target)
        return targets

    @staticmethod
    def _independent(actions: set[str]) -> set[str]:
        return {a for a in actions if not a.startswith(("<forward", "<selector:", "<variable:"))}

    def _requires_submit(self, form: str, standalone: set[str], forwarding_only: bool) -> bool:
        if not any(("submit", node) in self.listeners for node in self._ancestors(form)):
            return False
        if forwarding_only:
            return True
        required = self._actions(form, "submit")
        controls = self.controls[form]
        explicit = any(c.role == "submit" for c in controls)
        implicit = sum(c.role == "text" for c in controls) == 1
        local: set[str] = set()
        live: set[str] = set()
        has_submitter = False
        for control in controls:
            if not control.available:
                continue
            if control.role == "submit":
                has_submitter = True
                click = self._independent(self._actions(control.node, "click"))
                if not click or not required.issubset(click - {"<unknown>"}):
                    return True
            elif control.role == "button":
                click = self._actions(control.node, "click")
                # A separate Reset or Hint cannot make a forwarding-only Check work.
                if "<forward>" in click and not self._independent(click):
                    return True
                local.update(click)
            else:
                live.update(self._actions(control.node, "input", "change"))
                if control.role == "choice":
                    live.update(self._actions(control.node, "click"))
                if control.role == "text":
                    keys = self._actions(control.node, "keydown", "keyup", "keypress")
                    live.update(keys)
                    live.update(name.removesuffix("OnEnter") for name in keys)
        forwarded = "<forward>" in local or "<forward>" in live
        local = self._independent(local)
        live = self._independent(live)
        if not (explicit or implicit or forwarded):
            return False
        self._charge(len(standalone))
        if has_submitter:
            return False
        if not required:
            # Cancellation alone is harmless unless the only check control is inert.
            return (explicit or forwarded) and not (live or local or standalone)
        return not required <= ((local | live | standalone) - {"<unknown>"})

    def _ancestors(self, node: str | None) -> set[str]:
        seen = set()
        while node and node not in seen:
            seen.add(node)
            if len(seen) > self._max_depth:
                raise _FormLimit
            node = self.parent.get(node)
        return seen.union(self._roots)


def validate_form_interactions(html: str) -> tuple[bool, str]:
    check = _FormSubmissionCheck()
    try:
        check.feed(html)
        check.close()
        if check.relies_on_submit():
            return False, (
                "The preview blocks form submission before submit handlers run. "
                'Use <button type="button"> with a click handler for local actions'
            )
    except _FormLimit:
        return False, "Simplify the quiz markup or event handlers and retry."
    return True, ""
