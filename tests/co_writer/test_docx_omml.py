"""Native Word OMML equations in paragraphs and tables must survive DOCX import."""

from __future__ import annotations

from io import BytesIO

import docx
from docx.oxml import parse_xml

from deeptutor.co_writer.docx_converter import docx_to_markdown

_MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"


def _omml(inner: str):
    return parse_xml(f'<m:oMath xmlns:m="{_MATH_NS}">{inner}</m:oMath>')


def _omml_para(inner: str):
    return parse_xml(
        f'<m:oMathPara xmlns:m="{_MATH_NS}"><m:oMath>{inner}</m:oMath></m:oMathPara>'
    )


def _frac(num: str, den: str) -> str:
    return (
        "<m:f>"
        f"<m:num><m:r><m:t>{num}</m:t></m:r></m:num>"
        f"<m:den><m:r><m:t>{den}</m:t></m:r></m:den>"
        "</m:f>"
    )


def _rad(expr: str, deg: str | None = None) -> str:
    if deg is None:
        return (
            "<m:rad>"
            '<m:radPr><m:degHide m:val="1"/></m:radPr>'
            "<m:deg/>"
            f"<m:e><m:r><m:t>{expr}</m:t></m:r></m:e>"
            "</m:rad>"
        )
    return (
        "<m:rad>"
        f"<m:deg><m:r><m:t>{deg}</m:t></m:r></m:deg>"
        f"<m:e><m:r><m:t>{expr}</m:t></m:r></m:e>"
        "</m:rad>"
    )


def _save_bytes(document: docx.Document) -> bytes:
    buf = BytesIO()
    document.save(buf)
    return buf.getvalue()


def test_inline_omml_equations_stay_in_order_with_surrounding_text() -> None:
    document = docx.Document()
    p = document.add_paragraph("Compute ")
    p._p.append(_omml(_frac("1", "2a")))
    p.add_run(" and ")
    p._p.append(_omml(_rad("x")))
    p.add_run(" plus ")
    p._p.append(_omml(_rad("y", deg="3")))
    p.add_run(" over ")
    p._p.append(_omml(_frac("1", "a+b")))
    p.add_run(".")

    md = docx_to_markdown(_save_bytes(document))
    assert md == "Compute 1/2a and sqrt(x) plus root(3, y) over 1/(a+b)."


def test_equation_only_document_does_not_fail_as_empty() -> None:
    document = docx.Document()
    p = document.add_paragraph()
    p._p.append(_omml_para(_frac("1", "2a")))

    md = docx_to_markdown(_save_bytes(document))
    assert md == "1/2a"


def test_table_cell_omml_equation_is_preserved() -> None:
    document = docx.Document()
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Label"
    table.cell(0, 1).text = "Formula"
    table.cell(1, 0).text = "Inverse"
    cell_p = table.cell(1, 1).paragraphs[0]
    cell_p._p.append(_omml(_frac("1", "2a")))

    md = docx_to_markdown(_save_bytes(document))
    assert "| Inverse | 1/2a |" in md


def test_unsupported_omml_node_leaves_visible_marker() -> None:
    document = docx.Document()
    p = document.add_paragraph("Matrix: ")
    p._p.append(_omml("<m:m><m:mr><m:e><m:r><m:t>a</m:t></m:r></m:e></m:mr></m:m>"))

    md = docx_to_markdown(_save_bytes(document))
    assert "[unsupported equation: a]" in md
