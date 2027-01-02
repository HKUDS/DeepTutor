"""Tests for deeptutor.utils.document_extractor."""

from __future__ import annotations

import base64
import io
from random import Random
import sys
import zipfile

from docx import Document as DocxDocument
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from pptx import Presentation
from pptx.util import Inches
import pytest

from deeptutor.utils import document_extractor as document_extractor_module
from deeptutor.utils.document_extractor import (
    MAX_DOC_BYTES,
    MAX_EXTRACTED_CHARS_PER_DOC,
    CorruptDocumentError,
    DocumentTooLargeError,
    EmptyDocumentError,
    UnsupportedDocumentError,
    extract_documents_from_records,
    extract_epub_spine,
    extract_text_from_bytes,
    extract_text_from_path,
    is_document_extension,
    normalize_epub_archive,
)
from tests.docx_math_fixture import (
    EXPECTED_CHAIN_PARAGRAPHS,
    EXPECTED_EQUATION_PARAGRAPHS,
    _fraction,
    equation_chain_docx_bytes,
    native_equation_docx_bytes,
)

# ---------------------------------------------------------------------------
# Fixtures — generate office docs on the fly
# ---------------------------------------------------------------------------


def _make_docx(paragraphs: list[str]) -> bytes:
    doc = DocxDocument()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_xlsx(sheets: dict[str, list[list[object]]]) -> bytes:
    wb = Workbook()
    default = wb.active
    first = True
    for name, rows in sheets.items():
        ws = default if first else wb.create_sheet()
        ws.title = name
        for row in rows:
            ws.append(row)
        first = False
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_pptx(slides_text: list[list[str]]) -> bytes:
    prs = Presentation()
    for slide_texts in slides_text:
        slide = prs.slides.add_slide(prs.slide_layouts[5])  # blank-ish layout
        for i, text in enumerate(slide_texts):
            tb = slide.shapes.add_textbox(Inches(1), Inches(1 + i * 0.5), Inches(6), Inches(0.5))
            tb.text_frame.text = text
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


_PPTX_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_PPTX_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_PPTX_M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_PPTX_A14 = "http://schemas.microsoft.com/office/drawing/2010/main"
_PPTX_MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
_PPTX_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

# A native PowerPoint equation as Insert -> Equation writes it: OMML wrapped in
# ``a14:m`` inside a DrawingML paragraph. ``x = (-b ± sqrt(b^2-4ac)) / 2a``.
_PPTX_QUADRATIC_OMML = (
    f'<a14:m xmlns:a14="{_PPTX_A14}" xmlns:m="{_PPTX_M}"><m:oMathPara><m:oMath>'
    "<m:r><m:t>x=</m:t></m:r><m:f><m:num><m:r><m:t>−b±</m:t></m:r><m:rad>"
    '<m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/><m:e><m:sSup><m:e><m:r><m:t>b</m:t>'
    "</m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup><m:r><m:t>−4ac</m:t></m:r>"
    "</m:e></m:rad></m:num><m:den><m:r><m:t>2a</m:t></m:r></m:den></m:f>"
    "</m:oMath></m:oMathPara></a14:m>"
)


def _pptx_equation_shape_xml(shape_id: int, paragraph_xml: str) -> str:
    """One equation text box exactly as PowerPoint saves it.

    PowerPoint wraps any shape holding native math in ``mc:AlternateContent``:
    the ``a14`` choice carries the OMML, the fallback a rendered picture of it.
    """
    return (
        f'<mc:AlternateContent xmlns:mc="{_PPTX_MC}" xmlns:a="{_PPTX_A}" '
        f'xmlns:p="{_PPTX_P}" xmlns:r="{_PPTX_R}">'
        f'<mc:Choice xmlns:a14="{_PPTX_A14}" Requires="a14"><p:sp><p:nvSpPr>'
        f'<p:cNvPr id="{shape_id}" name="Equation {shape_id}"/><p:cNvSpPr txBox="1"/><p:nvPr/>'
        '</p:nvSpPr><p:spPr><a:xfrm><a:off x="914400" y="2743200"/><a:ext cx="5486400" '
        'cy="914400"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        f"<p:txBody><a:bodyPr/><a:lstStyle/>{paragraph_xml}</p:txBody></p:sp></mc:Choice>"
        f'<mc:Fallback><p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="Equation {shape_id}"/>'
        '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="914400" '
        'y="2743200"/><a:ext cx="5486400" cy="914400"/></a:xfrm><a:prstGeom prst="rect">'
        '<a:avLst/></a:prstGeom><a:blipFill><a:blip r:embed=""/><a:stretch><a:fillRect/>'
        "</a:stretch></a:blipFill></p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r>"
        '<a:rPr lang="en-US"/><a:t> </a:t></a:r></a:p></p:txBody></p:sp></mc:Fallback>'
        "</mc:AlternateContent>"
    )


def _pptx_with_native_equations() -> bytes:
    """Title, an equation-only text box, a text box with an inline equation, a table."""
    from lxml import etree

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    title = slide.shapes.add_textbox(Inches(1), Inches(0.5), Inches(6), Inches(0.5))
    title.text_frame.text = "Quadratic formula"
    spTree = slide.shapes._spTree
    spTree.append(
        etree.fromstring(
            _pptx_equation_shape_xml(100, f'<a:p xmlns:a="{_PPTX_A}">{_PPTX_QUADRATIC_OMML}</a:p>')
        )
    )
    inline = (
        f'<a:p xmlns:a="{_PPTX_A}"><a:r><a:t>Energy: </a:t></a:r>'
        f'<a14:m xmlns:a14="{_PPTX_A14}" xmlns:m="{_PPTX_M}"><m:oMath><m:r><m:t>E=m</m:t>'
        "</m:r><m:sSup><m:e><m:r><m:t>c</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r>"
        "</m:sup></m:sSup></m:oMath></a14:m><a:r><a:t> holds.</a:t></a:r></a:p>"
    )
    spTree.append(etree.fromstring(_pptx_equation_shape_xml(101, inline)))
    table = slide.shapes.add_table(1, 2, Inches(1), Inches(4), Inches(6), Inches(1)).table
    table.cell(0, 0).text = "Half"
    cell_paragraph = table.cell(0, 1).text_frame.paragraphs[0]._p
    cell_paragraph.append(
        etree.fromstring(
            f'<a14:m xmlns:a14="{_PPTX_A14}" xmlns:m="{_PPTX_M}"><m:oMath><m:f><m:num><m:r>'
            "<m:t>1</m:t></m:r></m:num><m:den><m:r><m:t>2</m:t></m:r></m:den></m:f>"
            "</m:oMath></a14:m>"
        )
    )
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


_CONTAINER_XML = (
    '<?xml version="1.0"?>'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="{opf}" media-type="application/oebps-package+xml"/>'
    "</rootfiles></container>"
)


def _make_epub(
    chapters: dict[str, str],
    spine: list[str] | None = None,
    *,
    opf_dir: str = "OEBPS",
    with_container: bool = True,
    with_opf: bool = True,
    wrapper: str = "",
    with_macosx: bool = False,
) -> bytes:
    """Build a minimal EPUB in memory.

    ``chapters`` maps member names (relative to ``opf_dir``) to XHTML body
    markup. ``spine`` is an ordered subset of chapter keys controlling the
    reading order; it defaults to the dict order.

    ``wrapper`` nests the whole book under one directory and ``with_macosx``
    adds AppleDouble resource forks — together, what macOS Finder's "Compress"
    produces.
    """
    opf_path = f"{opf_dir}/content.opf"
    manifest = "".join(
        f'<item id="ch{i}" href="{name}" media-type="application/xhtml+xml"/>'
        for i, name in enumerate(chapters)
    )
    ids = {name: f"ch{i}" for i, name in enumerate(chapters)}
    spine_ids = spine if spine is not None else list(chapters)
    spine_xml = "".join(f'<itemref idref="{ids[name]}"/>' for name in spine_ids)
    opf = (
        '<?xml version="1.0"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        f"<manifest>{manifest}</manifest><spine>{spine_xml}</spine></package>"
    )
    root = f"{wrapper}/" if wrapper else ""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{root}mimetype", "application/epub+zip")
        if with_container:
            zf.writestr(f"{root}META-INF/container.xml", _CONTAINER_XML.format(opf=opf_path))
        if with_opf:
            zf.writestr(f"{root}{opf_path}", opf)
        for name, body in chapters.items():
            zf.writestr(
                f"{root}{opf_dir}/{name}",
                f'<html xmlns="http://www.w3.org/1999/xhtml"><body>{body}</body></html>',
            )
            if with_macosx:
                # AppleDouble: the content file's name and extension, binary
                # resource-fork bytes inside.
                zf.writestr(f"__MACOSX/{opf_dir}/._{name}", b"\x00\x05\x16\x07" + b"\x00" * 60)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# is_document_extension
# ---------------------------------------------------------------------------


class TestIsDocumentExtension:
    def test_office(self) -> None:
        assert is_document_extension("foo.pdf")
        assert is_document_extension("foo.DOCX")
        assert is_document_extension("report.xlsx")
        assert is_document_extension("deck.pptx")
        assert is_document_extension("book.epub")

    def test_text_and_code(self) -> None:
        # Any extension in FileTypeRouter.TEXT_EXTENSIONS should be supported.
        assert is_document_extension("notes.txt")
        assert is_document_extension("readme.md")
        assert is_document_extension("guide.mdx")
        assert is_document_extension("module.py")
        assert is_document_extension("config.yaml")
        assert is_document_extension("data.json")
        assert is_document_extension("index.html")
        assert is_document_extension("table.csv")

    def test_unsupported(self) -> None:
        assert not is_document_extension("foo.png")
        assert not is_document_extension("foo.zip")
        assert not is_document_extension("foo.exe")
        assert not is_document_extension("foo")
        assert not is_document_extension("")


# ---------------------------------------------------------------------------
# extract_text_from_bytes — happy paths
# ---------------------------------------------------------------------------


class TestExtractDocx:
    def test_basic_paragraphs(self) -> None:
        data = _make_docx(["Hello world", "Second paragraph", ""])
        text = extract_text_from_bytes("doc.docx", data)
        assert "Hello world" in text
        assert "Second paragraph" in text

    def test_path_helper_can_disable_chat_truncation(self, tmp_path) -> None:
        data = _make_docx(["a" * (MAX_EXTRACTED_CHARS_PER_DOC + 10)])
        path = tmp_path / "long.docx"
        path.write_bytes(data)

        text = extract_text_from_path(path, max_chars=None)

        assert len(text) > MAX_EXTRACTED_CHARS_PER_DOC
        assert "truncated" not in text

    def test_ooxml_fallback_without_python_docx(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(document_extractor_module, "DocxDocument", None)
        data = _make_docx(["Fallback paragraph", "第二段"])

        text = extract_text_from_bytes("doc.docx", data)

        assert "Fallback paragraph" in text
        assert "第二段" in text

    def test_raw_ooxml_fallback_preserves_equation_structure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail_rich_extraction(_data: bytes) -> None:
            raise ValueError("force raw OOXML fallback")

        monkeypatch.setattr(document_extractor_module, "extract_docx_rich", fail_rich_extraction)
        monkeypatch.setattr(document_extractor_module, "DocxDocument", None)

        text = extract_text_from_bytes("equations.docx", equation_chain_docx_bytes())

        for paragraph in EXPECTED_CHAIN_PARAGRAPHS:
            assert paragraph in text
        assert "Inline before 12 after." not in text
        assert "Cell power: y2" not in text

    def test_raw_ooxml_math_wins_over_flattened_python_docx_text(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from docx.oxml import OxmlElement

        def fail_rich_extraction(_data: bytes) -> None:
            raise ValueError("force fallback selection")

        monkeypatch.setattr(document_extractor_module, "extract_docx_rich", fail_rich_extraction)

        doc = DocxDocument()
        paragraph = doc.add_paragraph("Context " + "word " * 200 + "Equation: ")
        math = OxmlElement("m:oMath")
        math.append(_fraction("1", "2"))
        paragraph._p.append(math)
        buffer = io.BytesIO()
        doc.save(buffer)

        text = extract_text_from_bytes("equations.docx", buffer.getvalue())

        assert "Equation: 1/2" in text
        assert "Equation: 12" not in text


class TestExtractXlsx:
    def test_stale_sheet_dimensions_do_not_hide_cells(self) -> None:
        data = _make_xlsx({"Grades": [["Name", None, "Score"], ["Marta", None, 98]]})
        buffer = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(buffer, "w") as target:
            for name in source.namelist():
                content = source.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    content = content.replace(b'<dimension ref="A1:C2"', b'<dimension ref="A1:A1"')
                target.writestr(name, content)

        assert extract_text_from_bytes("grades.xlsx", buffer.getvalue()) == (
            "--- Sheet: Grades ---\nName\t\tScore\nMarta\t\t98"
        )

    def test_wide_row_does_not_spend_the_text_budget_on_earlier_rows(self) -> None:
        data = _make_xlsx(
            {"Grades": [["Name", None, "Score"], ["Marta", None, 98], [None] * 100 + ["Note"]]}
        )

        text = extract_text_from_bytes("grades.xlsx", data, max_chars=80)

        assert text.startswith("--- Sheet: Grades ---\nName\t\tScore\nMarta\t\t98\n")

    def test_ooxml_fallback_distinguishes_booleans_from_numbers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        data = _make_xlsx({"Survey": [[True, False, 1, 0, "1", "0"]]})
        expected = extract_text_from_bytes("survey.xlsx", data)
        assert expected == "--- Sheet: Survey ---\nTrue\tFalse\t1\t0\t1\t0"

        monkeypatch.setattr(document_extractor_module, "load_workbook", None)
        assert extract_text_from_bytes("survey.xlsx", data) == expected

    def test_chartsheet_between_worksheets(self) -> None:
        workbook = Workbook()
        scores = workbook.active
        scores.title = "Scores"
        scores.append([92])
        chart = BarChart()
        chart.add_data(Reference(scores, min_col=1, min_row=1, max_row=1))
        workbook.create_chartsheet("Chart").add_chart(chart)
        workbook.create_sheet("Notes").append(["Exam result"])
        buffer = io.BytesIO()
        workbook.save(buffer)

        assert extract_text_from_bytes("exam.xlsx", buffer.getvalue()) == (
            "--- Sheet: Scores ---\n92\n\n--- Sheet: Notes ---\nExam result"
        )

    def test_multiple_sheets(self) -> None:
        data = _make_xlsx(
            {
                "Alpha": [["a1", "b1"], ["a2", 42]],
                "Beta": [["x", "y"]],
            }
        )
        text = extract_text_from_bytes("book.xlsx", data)
        assert "--- Sheet: Alpha ---" in text
        assert "--- Sheet: Beta ---" in text
        assert "a1" in text and "42" in text
        assert "x" in text

    def test_ooxml_fallback_without_openpyxl(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(document_extractor_module, "load_workbook", None)
        data = _make_xlsx({"Alpha": [["name", "score"], ["alice", 98]]})

        text = extract_text_from_bytes("book.xlsx", data)

        assert "--- Sheet: Alpha ---" in text
        assert "alice" in text
        assert "98" in text


class TestExtractPptx:
    def test_basic_slides(self) -> None:
        data = _make_pptx([["Slide 1 title", "Slide 1 body"], ["Slide 2 only text"]])
        text = extract_text_from_bytes("deck.pptx", data)
        assert "--- Slide 1 ---" in text
        assert "--- Slide 2 ---" in text
        assert "Slide 1 title" in text
        assert "Slide 2 only text" in text

    @pytest.mark.parametrize("reader", ["rich", "python-pptx", "ooxml"])
    def test_table_keeps_empty_cells_in_their_columns(
        self, monkeypatch: pytest.MonkeyPatch, reader: str
    ) -> None:
        if reader == "ooxml":
            monkeypatch.setattr(document_extractor_module, "PptxPresentation", None)
        if reader != "rich":
            monkeypatch.setattr(
                document_extractor_module,
                "extract_pptx_rich",
                lambda data: (_ for _ in ()).throw(ValueError("rich path off")),
            )
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        rows = [
            ["Name", "Score", "Grade"],
            ["Ada", "", "A"],
            ["Bob", "", ""],
            ["", "71", "B"],
            ["", "", ""],
        ]
        table = slide.shapes.add_table(5, 3, Inches(1), Inches(1), Inches(6), Inches(2)).table
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
        buf = io.BytesIO()
        prs.save(buf)

        text = extract_text_from_bytes("deck.pptx", buf.getvalue())

        assert text == "--- Slide 1 ---\nName\tScore\tGrade\nAda\t\tA\nBob\n\t71\tB"

    def test_ooxml_fallback_without_python_pptx(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(document_extractor_module, "PptxPresentation", None)
        data = _make_pptx([["Fallback slide", "第二行"]])

        text = extract_text_from_bytes("deck.pptx", data)

        assert "--- Slide 1 ---" in text
        assert "Fallback slide" in text
        assert "第二行" in text

    def test_native_equations_render_as_math(self) -> None:
        """Regression for #3621: OMML in slides reaches the chat text as math."""
        text = extract_text_from_bytes("equations.pptx", _pptx_with_native_equations())

        assert text == (
            "--- Slide 1 ---\n"
            "Quadratic formula\n"
            "x=(−b±sqrt(b^2−4ac))/2a\n"
            "Energy: E=mc^2 holds.\n"
            "Half\t1/2"
        )

    @pytest.mark.parametrize("reader", ["rich", "text"])
    def test_ooxml_fallback_preserves_native_equations(
        self, monkeypatch: pytest.MonkeyPatch, reader: str
    ) -> None:
        data = _pptx_with_native_equations()
        if reader == "rich":
            monkeypatch.setitem(sys.modules, "pptx", None)
            text = extract_text_from_bytes("equations.pptx", data)
        else:
            monkeypatch.setattr(document_extractor_module, "PptxPresentation", None)
            (text,) = document_extractor_module.extract_pptx_text_slides(data, "equations.pptx")

        assert "x=(−b±sqrt(b^2−4ac))/2a" in text
        assert "Energy: E=mc^2 holds." in text
        assert text.endswith("1/2")


class TestExtractEpub:
    def test_follows_spine_reading_order(self) -> None:
        data = _make_epub(
            {
                "chap1.xhtml": "<h1>Chapter One</h1><p>Alpha text.</p>",
                "chap2.xhtml": "<h1>Chapter Two</h1><p>Beta text.</p>",
            },
            spine=["chap2.xhtml", "chap1.xhtml"],
        )

        text = extract_text_from_bytes("book.epub", data)

        assert text.index("Chapter Two") < text.index("Chapter One")
        assert "Alpha text." in text
        assert "Beta text." in text

    def test_inline_markup_keeps_word_boundaries(self) -> None:
        data = _make_epub({"c.xhtml": "<p>Hello <b>world</b>. <i>Nice</i> day.</p>"})

        text = extract_text_from_bytes("book.epub", data)

        assert "Hello world. Nice day." in text

    @pytest.mark.parametrize("trailer", ["", "<p>unclosed"], ids=["xhtml", "html-fallback"])
    def test_preformatted_code_keeps_indentation_and_spacing(self, trailer: str) -> None:
        data = _make_epub(
            {
                "c.xhtml": (
                    "First   example:"
                    "<pre><code>def greet():\n    <span>return</span> 'hello  world'</code></pre>"
                    "Next   example:<pre>if ready:<br/>\trun()\n\nfinish()</pre>"
                    f"End.{trailer}"
                )
            }
        )

        text = extract_text_from_bytes("book.epub", data)

        assert text.startswith(
            "First example:\ndef greet():\n    return 'hello  world'\n"
            "Next example:\nif ready:\n\trun()\n\nfinish()\nEnd."
        )

    def test_minified_table_cells_are_not_glued_together(self) -> None:
        # Commercially produced EPUBs often ship whitespace-free XHTML. Without
        # a separator after each cell, "Revenue" / "100" / "Q1" merge into one
        # unreadable token.
        data = _make_epub(
            {"c.xhtml": "<table><tr><td>Revenue</td><td>100</td><td>Q1</td></tr></table>"}
        )

        text = extract_text_from_bytes("book.epub", data)

        assert "Revenue100Q1" not in text
        assert "Revenue" in text
        assert "100" in text
        assert "Q1" in text

    @pytest.mark.parametrize("trailer", ["", "<p>unclosed"], ids=["xhtml", "html-fallback"])
    def test_text_before_a_nested_block_keeps_its_own_line(self, trailer: str) -> None:
        # A parent item's own text is followed directly by its nested list.
        # The unclosed tag makes the second case take the tolerant HTML parser.
        data = _make_epub(
            {
                "c.xhtml": (
                    "<ul><li>Fruit<ul><li>Apple</li><li>Pear</li></ul></li><li>Bread</li></ul>"
                    f"{trailer}"
                )
            }
        )

        lines = extract_text_from_bytes("book.epub", data).splitlines()

        assert lines[:4] == ["Fruit", "Apple", "Pear", "Bread"]

    def test_scripts_and_styles_are_dropped(self) -> None:
        data = _make_epub(
            {
                "c.xhtml": (
                    "<style>body{color:red}</style><script>var x=1;</script><p>Visible only.</p>"
                )
            }
        )

        text = extract_text_from_bytes("book.epub", data)

        assert "Visible only." in text
        assert "color:red" not in text
        assert "var x" not in text

    def test_falls_back_to_archive_order_without_container(self) -> None:
        data = _make_epub(
            {"a.xhtml": "<p>First member.</p>", "b.xhtml": "<p>Second member.</p>"},
            with_container=False,
        )

        text = extract_text_from_bytes("book.epub", data)

        assert "First member." in text
        assert "Second member." in text

    def test_falls_back_to_archive_order_without_opf(self) -> None:
        data = _make_epub({"only.xhtml": "<p>Solo chapter.</p>"}, with_opf=False)

        text = extract_text_from_bytes("book.epub", data)

        assert "Solo chapter." in text

    def test_a_finder_compressed_epub_still_reads_as_the_book_it_is(self) -> None:
        """macOS "Compress" wraps the book in a folder and adds ``__MACOSX``.

        Both together used to defeat the package lookup: the container was no
        longer at the archive root, so resolution fell back to matching file
        extensions, which picked up the AppleDouble forks as chapters. The
        reader then reported "Could not load this section" on binary members
        that were never part of the book (#1447).
        """
        data = _make_epub(
            {
                "index_split_000.xhtml": "<h1>Chapter One</h1><p>Alpha text.</p>",
                "index_split_001.xhtml": "<h1>Chapter Two</h1><p>Beta text.</p>",
            },
            spine=["index_split_001.xhtml", "index_split_000.xhtml"],
            wrapper="MyBook",
            with_macosx=True,
        )

        units, _ = extract_epub_spine(data, "book.epub")

        assert [unit.title for unit in units] == ["Chapter Two", "Chapter One"]
        assert all("__MACOSX" not in unit.href for unit in units)

    def test_resource_forks_are_not_chapters_even_without_a_package(self) -> None:
        """The extension-matching fallback must not read AppleDouble bytes."""
        data = _make_epub(
            {"a.xhtml": "<p>First member.</p>"},
            with_container=False,
            with_macosx=True,
        )

        units, _ = extract_epub_spine(data, "book.epub")

        assert [unit.href for unit in units] == ["OEBPS/a.xhtml"]

    def _absolute_href_book(
        self,
        rootfile: str = "OEBPS/content.opf",
        *,
        wrapper: str = "",
        with_ncx: bool = False,
    ) -> bytes:
        """Book whose spine, nav, and container all use root-absolute hrefs."""
        navigation_item = (
            '<item id="toc" href="/OEBPS/toc.ncx" media-type="application/x-dtbncx+xml"/>'
            if with_ncx
            else '<item id="nav" href="/OEBPS/nav.xhtml" media-type="application/xhtml+xml"'
            ' properties="nav"/>'
        )
        spine_attributes = ' toc="toc"' if with_ncx else ""
        opf = (
            '<?xml version="1.0"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            "<manifest>"
            f"{navigation_item}"
            '<item id="c1" href="/OEBPS/chap1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="c2" href="chap2.xhtml" media-type="application/xhtml+xml"/>'
            "</manifest>"
            f'<spine{spine_attributes}><itemref idref="c1"/><itemref idref="c2"/></spine>'
            "</package>"
        )
        nav = (
            '<html xmlns="http://www.w3.org/1999/xhtml" '
            'xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav epub:type="toc"><ol>'
            '<li><a href="/OEBPS/chap1.xhtml">Chapter One</a></li>'
            '<li><a href="chap2.xhtml">Chapter Two</a></li>'
            "</ol></nav></body></html>"
        )
        ncx = (
            '<?xml version="1.0"?>'
            '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>'
            '<navPoint id="one"><navLabel><text>Chapter One</text></navLabel>'
            '<content src="/OEBPS/chap1.xhtml"/></navPoint>'
            '<navPoint id="two"><navLabel><text>Chapter Two</text></navLabel>'
            '<content src="chap2.xhtml"/></navPoint>'
            "</navMap></ncx>"
        )
        root = f"{wrapper}/" if wrapper else ""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(f"{root}mimetype", "application/epub+zip")
            zf.writestr(f"{root}META-INF/container.xml", _CONTAINER_XML.format(opf=rootfile))
            zf.writestr(f"{root}OEBPS/content.opf", opf)
            zf.writestr(
                f"{root}OEBPS/{'toc.ncx' if with_ncx else 'nav.xhtml'}", ncx if with_ncx else nav
            )
            zf.writestr(
                f"{root}OEBPS/chap1.xhtml",
                '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                "<h1>Chapter One</h1><p>Alpha text.</p></body></html>",
            )
            zf.writestr(
                f"{root}OEBPS/chap2.xhtml",
                '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                "<h1>Chapter Two</h1><p>Beta text.</p></body></html>",
            )
        return buf.getvalue()

    def test_root_absolute_spine_hrefs_keep_their_chapters(self) -> None:
        data = self._absolute_href_book()

        text = extract_text_from_bytes("book.epub", data)

        assert text.index("Chapter One") < text.index("Chapter Two")
        assert "Alpha text." in text
        assert "Beta text." in text

    def test_root_absolute_nav_hrefs_keep_their_outline_rows(self) -> None:
        data = self._absolute_href_book()

        _, outline = extract_epub_spine(data, "book.epub")

        assert [(row.title, row.locator) for row in outline] == [
            ("Chapter One", 1),
            ("Chapter Two", 2),
        ]

    def test_wrapped_root_absolute_spine_and_nav_hrefs_keep_their_rows(self) -> None:
        data = self._absolute_href_book(wrapper="Book")

        units, outline = extract_epub_spine(data, "book.epub")

        assert [unit.href for unit in units] == [
            "Book/OEBPS/chap1.xhtml",
            "Book/OEBPS/chap2.xhtml",
        ]
        assert [(row.title, row.locator) for row in outline] == [
            ("Chapter One", 1),
            ("Chapter Two", 2),
        ]

    def test_wrapped_root_absolute_ncx_hrefs_keep_their_outline_rows(self) -> None:
        data = self._absolute_href_book(wrapper="Book", with_ncx=True)

        _, outline = extract_epub_spine(data, "book.epub")

        assert [(row.title, row.locator) for row in outline] == [
            ("Chapter One", 1),
            ("Chapter Two", 2),
        ]

    def test_root_absolute_container_rootfile_still_opens_the_package(self) -> None:
        # Without the package the reader falls back to archive order; the spine
        # deliberately lists chapter two first so the order proves the OPF was
        # found through the absolute rootfile path.
        opf = (
            '<?xml version="1.0"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            "<manifest>"
            '<item id="c1" href="chap1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="c2" href="chap2.xhtml" media-type="application/xhtml+xml"/>'
            "</manifest>"
            '<spine><itemref idref="c2"/><itemref idref="c1"/></spine>'
            "</package>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("mimetype", "application/epub+zip")
            zf.writestr(
                "META-INF/container.xml",
                _CONTAINER_XML.format(opf="/OEBPS/content.opf"),
            )
            zf.writestr("OEBPS/content.opf", opf)
            zf.writestr(
                "OEBPS/chap1.xhtml",
                '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                "<h1>Chapter One</h1><p>Alpha text.</p></body></html>",
            )
            zf.writestr(
                "OEBPS/chap2.xhtml",
                '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                "<h1>Chapter Two</h1><p>Beta text.</p></body></html>",
            )

        text = extract_text_from_bytes("book.epub", buf.getvalue())

        assert text.index("Chapter Two") < text.index("Chapter One")

    def test_archive_normalization_preserves_a_root_level_book(self) -> None:
        data = _make_epub({"a.xhtml": "<p>Readable.</p>"})

        assert normalize_epub_archive(data, "book.epub") is data

    def test_archive_normalization_rejects_a_bad_zip(self) -> None:
        with pytest.raises(CorruptDocumentError, match="failed to open"):
            normalize_epub_archive(b"not a zip", "book.epub")

    def test_archive_normalization_repairs_a_finder_package(self) -> None:
        data = _make_epub(
            {"a.xhtml": "<p>Readable.</p>"},
            wrapper="MyBook",
            with_macosx=True,
        )

        normalized = normalize_epub_archive(data, "book.epub")

        with zipfile.ZipFile(io.BytesIO(normalized)) as zf:
            infos = zf.infolist()
            mimetype = zf.read("mimetype")

        assert [info.filename for info in infos] == [
            "mimetype",
            "META-INF/container.xml",
            "OEBPS/content.opf",
            "OEBPS/a.xhtml",
        ]
        assert infos[0].compress_type == zipfile.ZIP_STORED
        assert mimetype == b"application/epub+zip"

    @pytest.mark.parametrize(
        "body",
        [
            "</head><body><p>Broken &nbsp; chapter</p></body>",
            "<body><p>Broken &nbsp; chapter</p></body>",
            "<span>Broken &nbsp; chapter</span>",
        ],
    )
    def test_malformed_xhtml_uses_tolerant_html_fallback(self, body: str) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("mimetype", "application/epub+zip")
            zf.writestr("META-INF/container.xml", _CONTAINER_XML.format(opf="OEBPS/content.opf"))
            zf.writestr(
                "OEBPS/content.opf",
                '<?xml version="1.0"?>'
                '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
                '<manifest><item id="c0" href="bad.xhtml"/>'
                '<item id="c1" href="good.xhtml"/></manifest>'
                '<spine><itemref idref="c0"/><itemref idref="c1"/></spine></package>',
            )
            zf.writestr(
                "OEBPS/bad.xhtml",
                "<html><head><title>Book metadata</title><style>p { color: red }</style>"
                f"{body}</html>",
            )
            zf.writestr("OEBPS/good.xhtml", "<html><body><p>Readable chapter.</p></body></html>")

        text = extract_text_from_bytes("book.epub", buf.getvalue())

        assert "Readable chapter." in text
        assert "Broken chapter" in text
        assert "Book metadata" not in text
        assert "color: red" not in text

    def test_rejects_suspicious_compression_ratio(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("mimetype", "application/epub+zip")
            zf.writestr("chapter.xhtml", f"<p>{'A' * 1_000_000}</p>")

        with pytest.raises(DocumentTooLargeError, match="compression ratio"):
            extract_text_from_bytes("book.epub", buf.getvalue())

    def test_rejects_excessive_member_count(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(document_extractor_module, "_EPUB_MAX_MEMBERS", 2)
        data = _make_epub({"chapter.xhtml": "<p>text</p>"})

        with pytest.raises(DocumentTooLargeError, match="too many archive members"):
            extract_text_from_bytes("book.epub", data)

    def test_bad_header_raises_corrupt(self) -> None:
        with pytest.raises(CorruptDocumentError):
            extract_text_from_bytes("book.epub", b"not a zip at all")

    def test_zip_without_text_raises_empty(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("mimetype", "application/epub+zip")
        with pytest.raises(EmptyDocumentError):
            extract_text_from_bytes("book.epub", buf.getvalue())


class TestExtractTextLike:
    def test_plain_txt(self) -> None:
        text = extract_text_from_bytes("note.txt", "hello world\nline two".encode("utf-8"))
        assert "hello world" in text
        assert "line two" in text

    def test_python_source(self) -> None:
        src = b"def greet(name: str) -> str:\n    return f'hi {name}'\n"
        text = extract_text_from_bytes("greet.py", src)
        assert "def greet" in text

    def test_json(self) -> None:
        text = extract_text_from_bytes("data.json", b'{"x": 42, "y": "ok"}')
        assert '"x": 42' in text

    def test_csv(self) -> None:
        text = extract_text_from_bytes("table.csv", b"a,b,c\n1,2,3\n")
        assert "a,b,c" in text
        assert "1,2,3" in text

    def test_markdown(self) -> None:
        text = extract_text_from_bytes("doc.md", b"# Heading\n\nBody.\n")
        assert "# Heading" in text

    def test_utf8_with_bom(self) -> None:
        # The candidate chain has utf-8 before utf-8-sig (same order as KB
        # pipeline), so BOM-prefixed bytes decode as utf-8 and the BOM is
        # retained. Mirror that behavior here.
        text = extract_text_from_bytes("note.txt", b"\xef\xbb\xbfhello")
        assert "hello" in text

    def test_gbk_fallback(self) -> None:
        # "你好" in GBK
        text = extract_text_from_bytes("note.txt", "你好".encode("gbk"))
        assert text == "你好"

    def test_svg(self) -> None:
        svg = (
            b'<?xml version="1.0"?>'
            b'<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
            b'<circle cx="50" cy="50" r="40" fill="red"/>'
            b'<text x="50" y="55">Hello</text>'
            b"</svg>"
        )
        text = extract_text_from_bytes("logo.svg", svg)
        assert "<svg" in text
        assert "<circle" in text
        assert "Hello" in text


class TestExtractPdf:
    def test_minimal_pdf(self) -> None:
        # Build a minimal valid PDF via pymupdf (dependency already in project).
        pytest.importorskip("fitz")
        import fitz  # noqa: WPS433

        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 72), "Hello PDF world")
        buf = io.BytesIO()
        doc.save(buf)
        doc.close()
        data = buf.getvalue()

        text = extract_text_from_bytes("sample.pdf", data)
        assert "Hello PDF world" in text
        assert "--- Page 1 ---" in text


# ---------------------------------------------------------------------------
# Failure modes
# ---------------------------------------------------------------------------


class TestFailureModes:
    def test_unsupported_extension(self) -> None:
        with pytest.raises(UnsupportedDocumentError):
            extract_text_from_bytes("foo.zip", b"\x00\x00")

    def test_empty_bytes(self) -> None:
        with pytest.raises(EmptyDocumentError):
            extract_text_from_bytes("foo.docx", b"")

    def test_too_large(self) -> None:
        fake = b"PK\x03\x04" + b"\x00" * (MAX_DOC_BYTES + 1)
        with pytest.raises(DocumentTooLargeError):
            extract_text_from_bytes("foo.docx", fake)

    def test_pdf_magic_mismatch(self) -> None:
        with pytest.raises(CorruptDocumentError):
            extract_text_from_bytes("foo.pdf", b"this is not a pdf")

    def test_ooxml_magic_mismatch(self) -> None:
        with pytest.raises(CorruptDocumentError):
            extract_text_from_bytes("foo.docx", b"not an office file")

    def test_corrupt_docx(self) -> None:
        # OOXML header but garbage body
        with pytest.raises(CorruptDocumentError):
            extract_text_from_bytes("foo.docx", b"PK\x03\x04" + b"\x00" * 512)

    def test_empty_docx_no_text(self) -> None:
        data = _make_docx([])  # no paragraphs
        with pytest.raises(EmptyDocumentError):
            extract_text_from_bytes("foo.docx", data)


# ---------------------------------------------------------------------------
# Truncation
# ---------------------------------------------------------------------------


class TestTruncation:
    def test_long_docx_is_truncated(self) -> None:
        # single paragraph of 250k chars → well over the 200k per-doc cap
        long_text = "a" * 250_000
        data = _make_docx([long_text])
        text = extract_text_from_bytes("big.docx", data)
        assert len(text) <= MAX_EXTRACTED_CHARS_PER_DOC + 200  # allow notice suffix
        assert "truncated" in text


# ---------------------------------------------------------------------------
# extract_documents_from_records
# ---------------------------------------------------------------------------


class TestExtractDocumentsFromRecords:
    @pytest.mark.parametrize("per_doc,total", [(10, 200), (200, 10), (10, 20), (10, 40)])
    def test_replay_keeps_original_truncation_notice(self, per_doc: int, total: int) -> None:
        limits = (200, 200, per_doc, total)
        first, records = extract_documents_from_records(
            [{"filename": "a.txt", "base64": base64.b64encode(b"a" * 50).decode()}],
            limits=limits,
        )
        replay, _ = extract_documents_from_records(
            [{"filename": "a.txt", "_replay_text": records[0]["extracted_text"]}],
            limits=limits,
        )
        expected = "41 chars total" if per_doc == 10 and total < 41 else "50 chars total"
        assert expected in first[0]
        assert replay == first

    @pytest.mark.parametrize("per_doc,total", [(100, 5), (7, 10), (3, 2), (50, 70)])
    def test_replay_matches_fresh_limits(self, per_doc, total):
        data = b"a" * 60 + b"... (truncated, 1234 chars total)"
        upload = {"filename": "a.txt", "base64": base64.b64encode(data).decode()}
        _, records = extract_documents_from_records([upload], limits=(200, 200, 100, 100))
        saved = records[0]
        limits = (200, 200, per_doc, total)
        fresh, _ = extract_documents_from_records([upload], limits=limits)
        replay, _ = extract_documents_from_records(
            [
                {
                    "filename": "a.txt",
                    "_replay_text": saved["extracted_text"],
                    "_replay_limits": saved["extraction_limits"],
                }
            ],
            limits=limits,
        )
        assert replay == fresh

    @pytest.mark.parametrize(
        "sizes,previous,current",
        [
            ([50_000], (100_000, 10_020), (10_000, 100_000)),
            ([12_000, 11_000], (15_000, 22_000), (10_000, 21_000)),
            ([50_000], (100_000, 10_000), (10_000, 10_010)),
            ([50_000], (10_000, 30_000), (20_000, 10_000)),
        ],
    )
    def test_replay_renders_new_notice_with_current_turn_budget(self, sizes, previous, current):
        uploads = [
            {"filename": "notes.txt", "base64": base64.b64encode(b"a" * size).decode()}
            for size in sizes
        ]
        _, saved = extract_documents_from_records(uploads, limits=(100_000, 100_000, *previous))
        limits = (100_000, 100_000, *current)
        fresh, _ = extract_documents_from_records(uploads, limits=limits)
        replay, _ = extract_documents_from_records(
            [
                {
                    "filename": item["filename"],
                    "_replay_text": item["extracted_text"],
                    "_replay_limits": item["extraction_limits"],
                }
                for item in saved
            ],
            limits=limits,
        )
        assert replay == fresh

    def test_replay_cannot_expand_a_saved_prefix_when_limits_increase(self):
        upload = {"filename": "a.txt", "base64": base64.b64encode(b"abcdeXYZ").decode()}
        first, saved = extract_documents_from_records([upload], limits=(100, 100, 10, 5))
        replay, _ = extract_documents_from_records(
            [
                {
                    "filename": "a.txt",
                    "_replay_text": saved[0]["extracted_text"],
                    "_replay_limits": saved[0]["extraction_limits"],
                }
            ],
            limits=(100, 100, 100, 100),
        )
        assert replay == first

    @pytest.mark.parametrize(
        "preview", ["abcdef", "abcd... (truncated, 6 chars total; turn quota hit)"]
    )
    def test_legacy_zip_replay_clips_the_preview_before_the_turn_limit(self, preview):
        replay, _ = extract_documents_from_records(
            [{"filename": "notes.zip", "_replay_text": preview}], limits=(100, 100, 3, 5)
        )
        assert replay == ["[File: notes.zip]\nabc"]

    def test_legacy_replay_preserves_image_notices_outside_budget(self):
        notices = (
            "\n[1 more embedded images in this file not attached (count/size limit)]"
            "\n[2 embedded images from this file are attached to this message; "
            "their numbers match the [图片 N] markers in this text]"
        )
        saved = "abcde... (truncated, 100 chars total)" + notices
        replay, _ = extract_documents_from_records(
            [{"filename": "notes.docx", "_replay_text": saved}], limits=(200, 200, 3, 100)
        )
        assert replay == ["[File: notes.docx]\nabc... (truncated, 100 chars total)" + notices]

    def test_replay_obeys_reduced_text_budget(self) -> None:
        records = [
            {"filename": "notes.docx", "_replay_text": "First"},
            {"filename": "notes.md", "_replay_text": "Second"},
            {"filename": "notes.txt", "_replay_text": "Third"},
        ]
        contexts, updated = extract_documents_from_records(records, limits=(200, 200, 5, 8))
        assert contexts[0] == "[File: notes.docx]\nFirst"
        assert contexts[1].startswith("[File: notes.md]\nSec... (truncated")
        assert "quota exceeded" in contexts[2]
        assert updated[1]["extracted_chars"] == len(updated[1]["extracted_text"])
        assert not updated[2].get("extracted_text")
        assert all("_replay_text" not in record for record in updated)

    def test_pdf_uses_one_image_pass_for_page_markers_and_attachments(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from PIL import Image
        import pymupdf

        image = io.BytesIO()
        Image.frombytes("RGB", (100, 100), Random(0).randbytes(30_000)).save(image, format="PNG")
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            page.insert_text((40, 60), "Figure on page one")
            page.insert_image(pymupdf.Rect(40, 90, 140, 190), stream=image.getvalue())
            pdf_bytes = pdf.tobytes()

        harvest = document_extractor_module.extract_pdf_images
        calls = []

        def count_harvest(data: bytes):
            calls.append(len(data))
            return harvest(data)

        monkeypatch.setattr(document_extractor_module, "extract_pdf_images", count_harvest)
        texts, records = extract_documents_from_records(
            [
                {
                    "id": "pdf",
                    "filename": "figure.pdf",
                    "base64": base64.b64encode(pdf_bytes).decode(),
                }
            ]
        )

        assert calls == [len(pdf_bytes)]
        assert "Figure on page one" in texts[0]
        assert "[图片 1:" in texts[0]
        assert records[0]["id"] == "pdf-e01"
        assert records[0]["embedded"] is True
        assert records[1]["id"] == "pdf"

    def test_native_word_equations_reach_chat_attachment_text(self) -> None:
        records = [
            {
                "type": "file",
                "filename": "equations.docx",
                "base64": base64.b64encode(native_equation_docx_bytes()).decode(),
                "mime_type": (
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                ),
                "url": "",
            }
        ]

        doc_texts, updated = extract_documents_from_records(records)

        assert len(doc_texts) == 1
        for paragraph in EXPECTED_EQUATION_PARAGRAPHS:
            assert paragraph in doc_texts[0]
        assert "Fraction: 12 + 13." not in doc_texts[0]
        assert updated[0]["extracted_text"] == "\n\n".join(EXPECTED_EQUATION_PARAGRAPHS)

    def test_mixed_image_and_doc(self) -> None:
        docx_bytes = _make_docx(["hello there"])
        docx_b64 = base64.b64encode(docx_bytes).decode()
        image_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode()

        records = [
            {
                "type": "image",
                "filename": "pic.png",
                "base64": image_b64,
                "mime_type": "image/png",
                "url": "",
            },
            {
                "type": "file",
                "filename": "note.docx",
                "base64": docx_b64,
                "mime_type": "",
                "url": "",
            },
        ]

        doc_texts, updated = extract_documents_from_records(records)

        assert len(doc_texts) == 1
        assert "[File: note.docx]" in doc_texts[0]
        assert "hello there" in doc_texts[0]

        # image record untouched
        assert updated[0]["base64"] == image_b64
        # doc record base64 cleared, extracted_chars set
        assert updated[1]["base64"] == ""
        assert updated[1]["extracted_chars"] > 0

    def test_unsupported_record_is_passthrough(self) -> None:
        records = [
            {"type": "file", "filename": "foo.exe", "base64": "AAAA", "mime_type": "", "url": ""}
        ]
        doc_texts, updated = extract_documents_from_records(records)
        assert doc_texts == []
        assert updated[0]["base64"] == "AAAA"  # untouched — not a doc extension

    def test_failed_extraction_emits_error_marker(self) -> None:
        records = [
            {
                "type": "file",
                "filename": "bad.pdf",
                "base64": base64.b64encode(b"not a pdf").decode(),
                "mime_type": "",
                "url": "",
            }
        ]
        doc_texts, updated = extract_documents_from_records(records)
        assert len(doc_texts) == 1
        assert "bad.pdf" in doc_texts[0]
        assert "could not be read" in doc_texts[0]
        assert updated[0]["base64"] == ""  # stripped even on failure

    def test_invalid_base64_emits_error_marker(self) -> None:
        records = [
            {
                "type": "file",
                "filename": "bad.docx",
                "base64": "!!!not base64!!!",
                "mime_type": "",
                "url": "",
            }
        ]
        doc_texts, updated = extract_documents_from_records(records)
        # invalid base64 with validate=False may silently decode or emit error — both
        # paths end up as an error marker since resulting bytes won't pass magic check
        assert len(doc_texts) == 1
        assert "bad.docx" in doc_texts[0]

    def test_limits_come_from_settings_layer(self, monkeypatch) -> None:
        """extract_documents_from_records honors the configured policy."""
        from deeptutor.services.config import runtime_settings as rs

        # Tiny caps prove the configured values flow through (defaults would
        # accept everything here).
        def set_limits(max_file: int, max_total: int) -> None:
            monkeypatch.setattr(
                rs,
                "get_chat_attachment_limits",
                lambda: rs.ChatAttachmentLimits(
                    max_file_bytes=max_file,
                    max_total_bytes=max_total,
                    max_chars_per_doc=100_000,
                    max_chars_total=100_000,
                ),
            )

        def record(name: str, payload: bytes) -> dict:
            return {
                "type": "file",
                "filename": name,
                "base64": base64.b64encode(payload).decode(),
                "mime_type": "",
                "url": "",
            }

        # Per-file cap: 5 bytes, generous total.
        set_limits(max_file=5, max_total=1000)
        doc_texts, updated = extract_documents_from_records(
            [record("big.txt", b"0123456789"), record("ok.txt", b"hello")]
        )
        assert "per-file limit" in doc_texts[0]
        assert doc_texts[1] == "[File: ok.txt]\nhello"
        assert updated[1]["extracted_chars"] == 5

        # Per-turn total: 8 bytes — the second 5-byte file blows it.
        set_limits(max_file=1000, max_total=8)
        doc_texts, _ = extract_documents_from_records(
            [record("a.txt", b"hello"), record("b.txt", b"world")]
        )
        assert doc_texts[0] == "[File: a.txt]\nhello"
        assert "quota exceeded" in doc_texts[1]

    def test_char_budget_comes_from_settings_layer(self, monkeypatch) -> None:
        from deeptutor.services.config import runtime_settings as rs

        monkeypatch.setattr(
            rs,
            "get_chat_attachment_limits",
            lambda: rs.ChatAttachmentLimits(
                max_file_bytes=10 * 1024 * 1024,
                max_total_bytes=25 * 1024 * 1024,
                max_chars_per_doc=100_000,
                max_chars_total=10,
            ),
        )
        records = [
            {
                "type": "file",
                "filename": "long.txt",
                "base64": base64.b64encode(b"a" * 40).decode(),
                "mime_type": "",
                "url": "",
            }
        ]
        doc_texts, updated = extract_documents_from_records(records)
        assert "truncated" in doc_texts[0]
        assert updated[0]["extracted_chars"] <= 10 + len(
            "... (truncated, 40 chars total; turn quota hit)"
        )


def _png(seed: int) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.frombytes("RGB", (64, 64), Random(seed).randbytes(64 * 64 * 3)).save(buffer, format="PNG")
    return buffer.getvalue()


def _docx_with_images(count: int) -> bytes:
    from docx.shared import Inches as DocxInches

    doc = DocxDocument()
    for index in range(count):
        doc.add_paragraph(f"Figure {index + 1}")
        doc.add_picture(io.BytesIO(_png(index)), width=DocxInches(0.5))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _pptx_with_images(count: int) -> bytes:
    prs = Presentation()
    for index in range(count):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.shapes.add_picture(io.BytesIO(_png(index)), Inches(1), Inches(1))
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


@pytest.mark.parametrize(
    ("filename", "builder"),
    [("deck.docx", _docx_with_images), ("deck.pptx", _pptx_with_images)],
)
def test_embedded_images_over_turn_cap_get_english_notice_and_names(
    monkeypatch: pytest.MonkeyPatch, filename: str, builder
) -> None:
    from deeptutor.utils.document_images import find_markers

    monkeypatch.setattr(document_extractor_module, "MAX_EMBEDDED_IMAGES_PER_TURN", 2)
    texts, records = extract_documents_from_records(
        [{"id": "doc", "filename": filename, "base64": base64.b64encode(builder(3)).decode()}]
    )

    images = [record for record in records if record.get("embedded")]
    assert [record["filename"] for record in images] == [
        "deck-image-01.png",
        "deck-image-02.png",
    ]
    assert "[1 more embedded images in this file not attached (count/size limit)]" in texts[0]
    assert "[2 embedded images from this file are attached to this message;" in texts[0]
    assert [index for index, _ in find_markers(texts[0])] == [1, 2, 3]
