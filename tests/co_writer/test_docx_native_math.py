from io import BytesIO
from zipfile import ZipFile

import docx
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
import pytest

from deeptutor.co_writer.docx_converter import (
    DocxConversionError,
    docx_to_markdown,
    markdown_to_docx,
)
from tests.docx_math_fixture import _delimiter, _fraction, _radical, _run, _subscript, _superscript


def _element(tag, *children, value=None):
    node = OxmlElement(tag)
    node.extend(children)
    if value is not None:
        node.set(qn("m:val"), value)
    return node


def _math(*children):
    return _element("m:oMath", *children)


def _fraction_type(kind):
    fraction = _fraction("5", "2")
    fraction.insert(0, _element("m:fPr", _element("m:type", value=kind)))
    return fraction


def _bytes(document):
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def _import(*nodes):
    document = docx.Document()
    document.add_paragraph()._p.extend(nodes)
    return docx_to_markdown(_bytes(document))


def _alternate_package(document, kind):
    output = BytesIO()
    with ZipFile(BytesIO(_bytes(document))) as source, ZipFile(output, "w") as archive:
        for name in source.namelist():
            data = source.read(name)
            if kind == "missing" and name == "_rels/.rels":
                continue
            if kind in {"#_top", "NULL"} and name == "word/_rels/document.xml.rels":
                data = data.replace(b'Target="styles.xml"', f'Target="{kind}"'.encode())
            if kind == "strict" and name.endswith((".xml", ".rels")):
                data = data.replace(
                    b"schemas.openxmlformats.org/wordprocessingml/2006/main",
                    b"purl.oclc.org/ooxml/wordprocessingml/main",
                ).replace(
                    b"schemas.openxmlformats.org/officeDocument/2006",
                    b"purl.oclc.org/ooxml/officeDocument",
                )
            if kind in {"dotx", "docm"} and name == "[Content_Types].xml":
                data = data.replace(
                    b"openxmlformats-officedocument.wordprocessingml.document.main+xml",
                    b"ms-word.document.macroEnabled.main+xml"
                    if kind == "docm"
                    else b"openxmlformats-officedocument.wordprocessingml.template.main+xml",
                )
            archive.writestr(name, data)
    return output.getvalue()


def _examples():
    a, b = _element("m:e", _run("A")), _element("m:e", _run("B"))
    return [
        _math(_delimiter(a, b, begin="{", end="}", separator=",")),
        _math(
            _run("P"),
            _delimiter(
                _element("m:e", _run("A")),
                _element("m:e", _run("B")),
                begin="(",
                end=")",
                separator="|",
            ),
        ),
        _math(_fraction_type("skw")),
        _math(_delimiter(_element("m:e", _run("0,1")), begin="[", end=")")),
        _math(
            _element(
                "m:nary",
                _element("m:sub", _run("i=1")),
                _element("m:sup", _run("n")),
                _element("m:e", _run("i")),
            )
        ),
        _math(_fraction_type("noBar")),
        _math(_fraction("1", "2a")),
        _math(_fraction_type("lin")),
    ]


@pytest.mark.parametrize("kind", ["#_top", "NULL", "missing", "docm", "dotx"])
def test_fallback_retains_existing_plain_math(kind):
    document = docx.Document()
    for equation in _examples():
        paragraph = document.add_paragraph("Before ")
        paragraph._p.append(equation)
        paragraph.add_run(" after")
    data = _alternate_package(document, kind)
    with pytest.raises((KeyError, ValueError)):
        docx.Document(BytesIO(data))
    expected = [
        "{A,B}",
        "P(A|B)",
        "5/2",
        "[0,1)",
        "[unsupported equation: i=1ni]",
        r"\[unsupported equation\]",
        r"\(\relax \frac{1}{2a}\)",
        "5/2",
    ]
    assert docx_to_markdown(data).split("\n\n") == [f"Before {item} after" for item in expected]


@pytest.mark.parametrize("kind", ["normal", "strict", "missing"])
@pytest.mark.parametrize("separate", [False, True])
def test_display_lines_with_paragraph_properties(kind, separate):
    document = docx.Document()
    paragraph = document.add_paragraph()
    paragraph.alignment = 1
    lines = [_math(_run("x=4")), _math(_run("y=1"))]
    for group in [[line] for line in lines] if separate else [lines]:
        props = _element("m:oMathParaPr", _element("m:jc", value="center"))
        paragraph._p.append(_element("m:oMathPara", props, *group))
    data = _bytes(document) if kind == "normal" else _alternate_package(document, kind)
    assert docx_to_markdown(data) == "\\(\\relax x=4\\)\n\n\\(\\relax y=1\\)"


@pytest.mark.parametrize("kind", ["strict", "dotx", "docm"])
def test_alternate_word_packages_preserve_prose_and_equations(kind):
    document = docx.Document()
    document.add_paragraph("Before")
    document.add_paragraph()._p.append(
        _math(
            _run("x="),
            _element("w:del", _run("4")),
            _run("5"),
            _element("m:r", _element("w:br")),
            _fraction("α", "2"),
        )
    )
    document.add_paragraph()._p.append(_math(_fraction_type("noBar")))
    document.add_paragraph("After")
    assert docx_to_markdown(_alternate_package(document, kind)) == (
        "Before\n\n\\(\\relax x=5\\)\n\n\\(\\relax \\frac{α}{2}\\)\n\n"
        "\\[unsupported equation\\]\n\nAfter"
    )


def test_word_control_and_run_formatting_preserve_structure():
    power = _superscript("β", "2")
    style = _element("w:rPr", _element("w:i"), _element("w:b"), _element("w:highlight"))
    power.insert(0, _element("m:sSupPr", _element("m:ctrlPr", style)))
    power.find(qn("m:sup")).append(_element("m:ctrlPr", _element("w:rPr", _element("w:i"))))
    run = power.find(qn("m:e"))[0]
    run.insert(0, _element("m:rPr", _element("m:sty", value="p"), _element("m:nor")))
    run.insert(1, _element("w:rPr", _element("w:rStyle"), _element("w:rFonts")))
    assert _import(_math(power)) == r"\(\relax {β}^{2}\)"


@pytest.mark.parametrize("tag", ["w:vanish", "w:webHidden", "w:specVanish"])
def test_hidden_run_and_explicitly_visible_replacement(tag):
    old, new = _run("4"), _run("5")
    old.insert(0, _element("w:rPr", _element(tag)))
    visible = _element(tag)
    visible.set(qn("w:val"), "off")
    new.insert(0, _element("w:rPr", visible))
    new.insert(0, _element("m:rPr", _element("m:scr", value="roman")))
    assert _import(_math(_run("x="), old, new)) == r"\(\relax x=5\)"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("αβθλ∞…→∈≈°′∂∆∙", r'αβθλ∞…→∈≈°\prime ∂{\char"2206}∙'),
        ("sin\u2061θ\u00a0=\u2009中文", r'sin{\char"2061}θ\nobreakspace{}=\,\text{中文}'),
        ("%&#${}_^~\\", r"\%\&\#\$\{\}\_\text{\textasciicircum}\text{\textasciitilde}\backslash"),
    ],
)
def test_word_literal_characters_round_trip(text, expected):
    result = _import(_math(_run(text)))
    assert result == rf"\(\relax {expected}\)"
    assert docx_to_markdown(markdown_to_docx(result)) == result


@pytest.mark.parametrize("tag", ["w:del", "w:moveFrom", "w:vanish"])
def test_hidden_fraction_control_does_not_turn_into_division(tag):
    control = _element(tag)
    if tag == "w:vanish":
        control = _element("w:rPr", control)
    node = _fraction("1", "2")
    node.insert(0, _element("m:fPr", _element("m:ctrlPr", control)))
    assert _import(_math(node)) == r"\[unsupported equation\]"


def test_formatted_break_and_script_alignment():
    run = _run("y=")
    run.insert(0, _element("m:rPr", _element("m:sty", value="i"), _element("m:brk")))
    scripts = _element(
        "m:sSubSup",
        _element("m:sSubSupPr", _element("m:alnScr")),
        _element("m:e", _run("N")),
        _element("m:sub", _run("s")),
        _element("m:sup", _run("H")),
    )
    assert (
        _import(_math(_run("x=0"), run, scripts))
        == "\\(\\relax x=0\\)\n\n\\(\\relax y={N}_{s}^{H}\\)"
    )


@pytest.mark.parametrize("index", [0, 1, 2, 3, 4, 5, 7])
def test_main_reader_still_marks_unsupported_equations(index):
    assert _import(_examples()[index]) == r"\[unsupported equation\]"


@pytest.mark.parametrize("tag", ["w:ins", "w:moveTo", "w:smartTag", "w:hyperlink"])
def test_wrapped_equations_stay_in_order(tag):
    hidden = _element("w:del", _math(_run("old")))
    content = _element("w:sdtContent", _math(_run("0")), _math(_superscript("x", "2")))
    assert _import(hidden, _element(tag, _element("w:sdt", content))) == (
        r"\(\relax 0\) \(\relax {x}^{2}\)"
    )


@pytest.mark.parametrize("tag", ["w:del", "w:moveFrom", "w:drawing"])
def test_hidden_equation_is_not_exposed(tag):
    with pytest.raises(DocxConversionError, match="no extractable text"):
        _import(_element(tag, _math(_run("old"))))


def test_only_unwrap_controls_containing_equations():
    document = docx.Document()
    paragraph = document.add_paragraph("Before ")
    paragraph._p.append(_element("w:sdt"))
    paragraph._p.append(_element("w:sdt", _element("w:sdtContent", paragraph.add_run("TOC")._r)))
    paragraph._p.append(_math(_run("a<b>c")))
    assert docx_to_markdown(_bytes(document)) == r"Before \(\relax a\lt b\gt c\)"


@pytest.mark.parametrize("tag", ["w:br", "w:cr"])
def test_break_and_revisions(tag):
    equation = _math(
        _run("x="),
        _element("w:moveFrom", _run("3")),
        _element("w:del", _run("4")),
        _element("w:ins", _run("5")),
        _element("m:r", _element(tag)),
        _element("w:moveTo", _run("y=0")),
    )
    assert _import(equation) == "\\(\\relax x=5\\)\n\n\\(\\relax y=0\\)"


def test_import_into_existing_blocks():
    document = docx.Document()
    document.add_heading("", 1)._p.append(_math(_radical("9")))
    document.add_paragraph(style="List Number")._p.append(_math(_subscript("a", "i")))
    cell = document.add_table(1, 1).cell(0, 0)
    cell.paragraphs[0]._p.append(_math(_run("a*b|c")))
    document.element.body.insert(0, _element("m:oMathPara", _math(_fraction("1", "2a"))))
    assert docx_to_markdown(_bytes(document)) == (
        "\\(\\relax \\frac{1}{2a}\\)\n\n# \\(\\relax \\sqrt{9}\\)\n\n"
        "1. \\(\\relax {a}_{i}\\)\n\n| \\(\\relax a\\ast b\\vert c\\) |\n| --- |"
    )


def test_fallback_mixed_display_keeps_each_equation():
    document = docx.Document()
    paragraph = document.add_paragraph()
    paragraph._p.append(_element("m:oMathPara", _examples()[6], _examples()[0], _examples()[5]))
    assert docx_to_markdown(_alternate_package(document, "missing")) == (
        "\\(\\relax \\frac{1}{2a}\\)\n\n{A,B}\n\n\\[unsupported equation\\]"
    )


@pytest.mark.parametrize("kind", ["missing", "strict"])
def test_raw_header_fallback_uses_same_policy(kind):
    document = docx.Document()
    header = document.sections[0].header
    header.paragraphs[0]._p.append(_examples()[0])
    header.add_paragraph()._p.append(_examples()[6])
    header.add_paragraph()._p.append(
        _math(_delimiter(_element("m:e", _fraction_type("noBar")), begin="(", end=")"))
    )
    assert docx_to_markdown(_alternate_package(document, kind)) == (
        ("AB" if kind == "strict" else "{A,B}")
        + "\n\n\\(\\relax \\frac{1}{2a}\\)\n\n\\[unsupported equation\\]"
    )


@pytest.mark.parametrize("kind", ["normal", "missing"])
def test_last_rendered_page_break_does_not_change_equation(kind):
    document = docx.Document()
    power = _superscript("x", "2")
    power.find(qn("m:e"))[0].insert(0, _element("w:lastRenderedPageBreak"))
    document.add_paragraph()._p.append(_math(power, _run("=4")))
    data = _bytes(document) if kind == "normal" else _alternate_package(document, kind)
    assert docx_to_markdown(data) == r"\(\relax {x}^{2}=4\)"


def test_cube_root_preserves_degree():
    assert _import(_math(_radical("8", degree="3"))) == r"\(\relax \sqrt[3]{8}\)"


def test_radical_degree_hidden_without_value():
    root = _radical("9")
    del root.find("m:radPr/m:degHide", root.nsmap).attrib[qn("m:val")]
    assert _import(_math(root)) == r"\(\relax \sqrt{9}\)"


def test_empty_radicand_is_unsupported():
    root = _radical("9")
    root.find(qn("m:e")).clear()
    assert _import(_math(root)) == r"\[unsupported equation\]"


def test_duplicate_degree_visibility_is_unsupported():
    root = _radical("9")
    root.find(qn("m:radPr")).append(_element("m:degHide", value="1"))
    assert _import(_math(root)) == r"\[unsupported equation\]"


def test_plain_fallback_backticks_are_word_text():
    document = docx.Document()
    paragraph = document.add_paragraph("`")
    paragraph._p.append(_math(_run("x")))
    paragraph.add_run("`")
    document.add_paragraph("Keep `this`")
    assert docx_to_markdown(_alternate_package(document, "missing")) == (
        r"\`\(\relax x\)\`" + "\n\nKeep `this`"
    )
