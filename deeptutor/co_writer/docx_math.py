"""Convert native Word equations to the notebook's editable inline math."""

from collections.abc import Iterator
from copy import deepcopy
import re
from typing import Any

from docx.oxml import OxmlElement
from docx.oxml.ns import nsmap, qn

_MATH = qn("m:oMath")
_DISPLAY = qn("m:oMathPara")
_MATH_TAGS = (_MATH, _DISPLAY)
_BODY, _CELL, _PARAGRAPH, _LINK, _TABLE = map(qn, ("w:body", "w:tc", "w:p", "w:hyperlink", "w:tbl"))
_SDT, _CONTENT = qn("w:sdt"), qn("w:sdtContent")
_INSERTED = {qn("w:ins"), qn("w:moveTo")}
_DELETED = {qn("w:del"), qn("w:moveFrom"), qn("w:delText")}
_WRAPPERS = _INSERTED | {_SDT, qn("w:smartTag")}
_CONTAINERS = {_BODY, _CELL, _PARAGRAPH, _LINK, _TABLE, qn("w:tr")}
_SPACE = r"\space{}"
_CHARACTERS = {
    **{char: "\\" + char for char in "%&#${}_"},
    "\\": r"\backslash ",
    "^": r"\text{\textasciicircum}",
    "~": r"\text{\textasciitilde}",
    "'": r"{\char39}",
    "`": r"{\char96}",
    "′": r"\prime ",
    "∆": r'{\char"2206}',
    "–": r"\text{–}",
    "\u2061": r'{\char"2061}',
    "\u00a0": r"\nobreakspace{}",
    "\u2009": r"\,",
    " ": _SPACE,
    "<": r"\lt ",
    ">": r"\gt ",
    "|": r"\vert ",
    "*": r"\ast ",
    "[": r"\lbrack ",
    "]": r"\rbrack ",
    "−": "-",
    "±": r"\pm ",
    "×": r"\times ",
    "÷": r"\div ",
    "·": r"\cdot ",
    "≤": r"\le ",
    "≥": r"\ge ",
    "≠": r"\ne ",
    "π": r"\pi ",
}
_ESCAPES = str.maketrans(_CHARACTERS)
_CJK = re.compile(r"[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff\uff01-\uff60]+")
_HIDDEN = {qn("w:vanish"), qn("w:webHidden"), qn("w:specVanish")}
_ANNOTATIONS = {
    qn("w:" + name)
    for name in (
        "bookmarkStart",
        "bookmarkEnd",
        "proofErr",
        "commentRangeStart",
        "commentRangeEnd",
        "lastRenderedPageBreak",
    )
}
_UNSUPPORTED = "[unsupported equation]"


class _UnsupportedEquation(Exception):
    pass


def prepare_native_math(body: Any) -> None:
    """Expose only wrappers on a visible equation's path to the existing block reader."""
    wrappers = set()
    equations = []
    for equation in body.iter(*_MATH_TAGS):
        path: list[Any] = []
        for parent in equation.iterancestors():
            if parent is body:
                wrappers.update(path)
                equations.append(equation)
                break
            if parent.tag in _WRAPPERS:
                if parent.tag == _SDT and parent.find("w:sdtPr/w:showingPlcHdr", nsmap) is not None:
                    break
                path.append(parent)
            elif parent.tag not in _CONTAINERS and parent.tag != _CONTENT:
                break

    for wrapper in wrappers:
        source = wrapper.find(_CONTENT) if wrapper.tag == _SDT else wrapper
        if source is not None:
            for child in list(source):
                wrapper.addprevious(child)
            wrapper.getparent().remove(wrapper)

    previous_run = None
    for equation in equations:
        parent = equation.getparent()
        if parent.tag in {_BODY, _CELL}:
            paragraph = OxmlElement("w:p")
            parent.replace(equation, paragraph)
            paragraph.append(equation)
            parent = paragraph
        if parent.tag not in {_PARAGRAPH, _LINK}:
            continue
        run = OxmlElement("w:r")
        text = "\n\n".join(_markdown_lines(equation))
        if previous_run is not None and equation.getprevious() is previous_run:
            text = ("\n\n" if equation.tag == _DISPLAY else " ") + text
        run.text = text
        previous_run = run
        parent.replace(equation, run)


_STRICT_MATH = "{http://purl.oclc.org/ooxml/officeDocument/math}"
_STRICT_WORD = "{http://purl.oclc.org/ooxml/wordprocessingml/main}"


def _transitional(name: str) -> str:
    return name.replace(_STRICT_MATH, f"{{{nsmap['m']}}}").replace(
        _STRICT_WORD, f"{{{nsmap['w']}}}"
    )


def _fallback_equation(source: Any) -> str | None:
    equation = source
    if source.tag != _MATH:
        # Keep the Strict source intact in case the plain reader needs it.
        equation = deepcopy(source)
        for node in equation.iter():
            node.tag = _transitional(node.tag)
            node.attrib = {_transitional(k): v for k, v in node.attrib.items()}
    lines = _markdown_lines(equation)
    if _UNSUPPORTED not in lines:
        return "\n\n".join(lines)
    # The plain reader would turn a binomial into division.
    if equation.find(".//m:f/m:fPr/m:type[@m:val='noBar']", nsmap) is not None:
        return r"\[unsupported equation\]"
    return None


def prepare_fallback_math(root: Any) -> None:
    """Let the existing reader handle every equation we cannot convert."""
    from deeptutor.utils.document_images import render_docx_text

    if root.find(".//{*}oMath") is None:
        return
    for parent in root.iter():
        container = _transitional(parent.tag)
        if container == _DISPLAY:
            parent.tag = _DISPLAY  # Preserve paragraph boundaries in Strict documents.
        previous = False
        for index, child in enumerate(parent):
            tag = _transitional(child.tag)
            if tag in _MATH_TAGS and container in {_BODY, _CELL}:
                paragraph = child.makeelement(_PARAGRAPH, {})
                paragraph.append(child)
                parent[index] = paragraph
            elif tag == _MATH:
                text = _fallback_equation(child)
                if text is None and container == _DISPLAY:
                    text = render_docx_text(child)
                if text is not None:
                    child.clear()
                    child.tag = qn("m:t")
                    separator = "\n\n" if container == _DISPLAY else " "
                    child.text = (separator if previous else "") + text
            previous = child.tag == qn("m:t")


def _visible_children(node: Any) -> Iterator[Any]:
    for child in node:
        if child.tag in _INSERTED:
            yield from _visible_children(child)
        elif child.tag not in _DELETED and child.tag not in _ANNOTATIONS:
            yield child


def _markdown_lines(equation: Any) -> list[str]:
    def render(nodes: list[Any]) -> list[str]:
        try:
            text = "".join(_tex(node) for node in nodes)
        except _UnsupportedEquation:
            return [_UNSUPPORTED]
        return [rf"\(\relax {line.strip()}\)" for line in text.splitlines() if line.strip()]

    lines: list[str] = []
    pending: list[Any] = []
    for child in _visible_children(equation):
        if child.tag == _MATH:
            lines.extend(render(pending))
            pending.clear()
            lines.extend(render(list(_visible_children(child))))
        elif child.tag != qn("m:oMathParaPr"):
            pending.append(child)
    lines.extend(render(pending))
    return lines


def _children(node: Any) -> str:
    return "".join(_tex(child) for child in _visible_children(node))


def _arguments(
    node: Any, name: str, names: tuple[str, ...], properties: tuple[str, ...] = ()
) -> tuple[list[str], dict[str, str]]:
    children = list(_visible_children(node))
    options: dict[str, str] = {}
    if children and children[0].tag == qn(f"m:{name}Pr"):
        for prop in children.pop(0):
            if prop.tag == qn("m:ctrlPr"):
                _check_control(prop)
                continue
            key = prop.tag.rsplit("}", 1)[-1] if isinstance(prop.tag, str) else ""
            if key not in properties:
                continue
            value = prop.get(qn("m:val"))
            if prop.tag != qn(f"m:{key}") or key in options or len(prop):
                raise _UnsupportedEquation
            if value is None and key != "degHide":
                raise _UnsupportedEquation
            options[key] = "1" if value is None else value
    if [child.tag for child in children] != [qn(f"m:{arg}") for arg in names]:
        raise _UnsupportedEquation
    values = [_children(child).strip(" ") for child in children]
    for arg, value in zip(names, values, strict=True):
        if "\n" in value or (arg != "deg" and not value.replace(_SPACE, "")):
            raise _UnsupportedEquation
    return values, options


def _hidden(node: Any) -> bool:
    properties = node.find(qn("w:rPr"))
    return properties is not None and any(
        prop.tag in _HIDDEN and prop.get(qn("w:val"), "1").lower() not in {"0", "false", "off"}
        for prop in properties
    )


def _check_control(node: Any) -> None:
    # An invisible operator can change the meaning of its visible operands.
    if _hidden(node) or any(child.tag in _DELETED for child in node):
        raise _UnsupportedEquation


def _tex(node: Any) -> str:
    tag = node.tag
    if tag in (qn("m:r"), qn("w:r")):
        if _hidden(node):
            return ""
        return _children(node)
    if tag in (qn("m:t"), qn("w:t")):
        if len(node):
            raise _UnsupportedEquation
        text = (node.text or "").translate(_ESCAPES)
        return _CJK.sub(lambda match: rf"\text{{{match[0]}}}", text)
    if tag in (qn("w:cr"), qn("w:br")) and not len(node):
        if node.get(qn("w:type"), "textWrapping") == "textWrapping":
            return "\n"
    if tag == qn("m:ctrlPr"):
        _check_control(node)
        return ""
    if tag in (qn("w:rPr"), qn("m:argPr")):
        return ""
    if tag == qn("m:rPr"):
        return "\n" if node.find(qn("m:brk")) is not None else ""
    if tag == qn("m:f"):
        (num, den), props = _arguments(node, "f", ("num", "den"), ("type",))
        if props.get("type", "bar") == "bar":
            return rf"\frac{{{num}}}{{{den}}}"
    if tag == qn("m:sSup"):
        (base, sup), _ = _arguments(node, "sSup", ("e", "sup"))
        return rf"{{{base}}}^{{{sup}}}"
    if tag == qn("m:sSub"):
        (base, sub), _ = _arguments(node, "sSub", ("e", "sub"))
        return rf"{{{base}}}_{{{sub}}}"
    if tag == qn("m:sSubSup"):
        (base, sub, sup), _ = _arguments(node, "sSubSup", ("e", "sub", "sup"))
        return rf"{{{base}}}_{{{sub}}}^{{{sup}}}"
    if tag == qn("m:rad"):
        (degree, base), props = _arguments(node, "rad", ("deg", "e"), ("degHide",))
        hidden = props.get("degHide", "0").lower()
        if hidden in {"1", "on", "true"}:
            return rf"\sqrt{{{base}}}"
        if degree.replace(_SPACE, "") and hidden in {"0", "off", "false"}:
            return rf"\sqrt[{degree}]{{{base}}}"
    if tag == qn("m:d"):
        (body,), props = _arguments(node, "d", ("e",), ("begChr", "endChr", "sepChr"))
        left = props.get("begChr", "(")
        right = props.get("endChr", ")")
        if (left, right) in {("(", ")"), ("[", "]"), ("|", "|")}:
            return left.translate(_ESCAPES) + body + right.translate(_ESCAPES)
    raise _UnsupportedEquation
