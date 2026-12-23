"""Offline exam import using real, in-memory files."""

from __future__ import annotations

import io
import zipfile

from docx import Document
from pypdf import PdfWriter
import pytest

from deeptutor.services.practice.exam_import import parse_exam
from deeptutor.services.practice.importing import MAX_BYTES, MAX_ROWS, normalize_question, preview


def test_markdown_preserves_multiline_content_and_does_not_guess_answers():
    data = """# 模拟试题
## **第1题：** 选出所有质数。
（A）2 （B）3 （C）4
【答案】A、B 【解析】2 和 3 是质数。
4 可以被 2 整除。
2、补全圆周率 ___
3.14 is an approximation.
（3）【判断题】地球绕太阳公转。
参考答案：√
4) Explain why plants need vitamin A.
""".encode("utf-8-sig")
    rows = parse_exam(data, "试卷.MD")
    assert [index for index, _ in rows] == [1, 2, 3, 4]
    first, second, third, fourth = [row for _, row in rows]
    assert first == {
        "question": "选出所有质数。",
        "question_type": "multi_choice",
        "options": {"A": "2", "B": "3", "C": "4"},
        "correct_answer": "A,B",
        "explanation": "2 和 3 是质数。\n4 可以被 2 整除。",
    }
    assert normalize_question(first)["correct_answer"] == "A,B"
    assert second["question"] == "补全圆周率 ___\n3.14 is an approximation."
    assert second["question_type"] == "fill_blank"
    assert second["correct_answer"] == ""
    assert third["question_type"] == "true_false"
    assert normalize_question(third)["correct_answer"] == "T"
    assert fourth["question"] == "Explain why plants need vitamin A."
    assert fourth["options"] == {}
    assert fourth["correct_answer"] == ""


def test_markdown_answer_key_uses_printed_numbers_not_row_positions():
    rows = parse_exam(
        b"""### Question 4: What is 2 + 2?
- A. 3
- B. 4
## Q7. Which are odd? A. 1 B. 2 C. 3
8. Explain it.
## Answer key
4. B 7. AC
8: Four is even.
Explanation: Divisible by two.
""",
        "exam.markdown",
    )
    first, second, third = [normalize_question(row) for _, row in rows]
    assert first["options"] == {"A": "3", "B": "4"}
    assert first["correct_answer"] == "B"
    assert second["question"] == "Which are odd?"
    assert second["correct_answer"] == "A,C"
    assert third["correct_answer"] == "Four is even."
    assert third["explanation"] == "Divisible by two."


def test_sections_decimal_answers_and_markdown_separators_survive_preview():
    source = """一、单项选择题（每题2分）
1. 首都？
A. 北京 B. 上海
答案：A.
---
二、判断题
2. 太阳从东方升起。
三、填空题
3. 圆周率保留两位小数
答案：3.14
四、多选题
4. 选出水果
A. 梨 B. 香蕉 C. 芹菜
五、简答题
5. 解释这段话。
答案：
这是作答内容。
"""
    result = preview(source.encode(), "mixed.md")
    assert result["errors"] == []
    assert [(q["question_type"], q["correct_answer"]) for q in result["questions"]] == [
        ("single_choice", "A"),
        ("true_false", ""),
        ("fill_blank", "3.14"),
        ("multi_choice", ""),
        ("short_answer", "这是作答内容。"),
    ]
    assert result["questions"][1]["question"] == "太阳从东方升起。"


def test_markdown_lists_with_bold_labels_and_compact_answer_key():
    source = """**1. What color?**
- **A.** Red
- **B.** Green
- **Answer**: **B**
- **Explanation:** Grass is green.
2. 请选择。 A. 直线 B. 曲线
【答案】A. 直线
3. 请选择。 A. 甲 B. 乙
4. 请选择。 A. 丙 B. 丁
参考答案：3.A，4.B
"""
    result = preview(source.encode(), "mixed.md")
    assert result["errors"] == []
    first, second, third, fourth = result["questions"]
    assert first["question"] == "What color?"
    assert first["options"] == {"A": "Red", "B": "Green"}
    assert first["explanation"] == "Grass is green."
    assert [q["correct_answer"] for q in (first, second, third, fourth)] == ["B", "A", "A", "B"]


def test_an_inline_answer_is_not_a_numbered_key():
    result = preview(
        "1. Calculate.\n答案：4.\n2. Pick.\nA. One B. Two\n答案：**B**".encode(),
        "q.md",
    )
    assert result["errors"] == []
    assert [q["correct_answer"] for q in result["questions"]] == ["4.", "B"]


def test_word_lists_and_table_text_follow_document_order():
    doc = Document()
    doc.add_heading("Quiz", 1)
    doc.add_paragraph("Pick a fruit.", style="List Number")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "A. Apple"
    table.cell(0, 1).text = "B. Spinach"
    doc.add_paragraph("Answer: A")
    doc.add_paragraph("What is 2 + 3?", style="List Number")
    doc.add_paragraph("答案：5")
    stream = io.BytesIO()
    doc.save(stream)
    rows = parse_exam(stream.getvalue(), "试卷.docx")
    first, second = [normalize_question(row) for _, row in rows]
    assert first["question"] == "Pick a fruit."
    assert first["options"] == {"A": "Apple", "B": "Spinach"}
    assert first["correct_answer"] == "A"
    assert second["question"] == "What is 2 + 3?"
    assert second["correct_answer"] == "5"


def test_word_direct_numbering_distinguishes_bullets_from_questions():
    word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    numbering = f"""<w:numbering xmlns:w="{word}">
        <w:abstractNum w:abstractNumId="2"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum>
        <w:abstractNum w:abstractNumId="3"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl></w:abstractNum>
        <w:num w:numId="7"><w:abstractNumId w:val="2"/></w:num>
        <w:num w:numId="8"><w:abstractNumId w:val="3"/></w:num>
    </w:numbering>"""
    paragraphs = "".join(
        f'<w:p><w:pPr><w:numPr><w:numId w:val="{num}"/></w:numPr></w:pPr>'
        f"<w:r><w:t>{text}</w:t></w:r></w:p>"
        for num, text in [(7, "Choose."), (8, "A. One"), (8, "B. Two"), (7, "Explain.")]
    )
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("word/numbering.xml", numbering)
        archive.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{word}"><w:body>{paragraphs}</w:body></w:document>',
        )
    first, second = preview(stream.getvalue(), "exam.docx")["questions"]
    assert first["question"] == "Choose."
    assert first["options"] == {"A": "One", "B": "Two"}
    assert second["question"] == "Explain."


def test_word_equations_keep_fraction_and_superscript_structure():
    # A plain concatenation of text runs would turn x²/3 into x23.
    document = """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
       xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">
       <w:body>
        <w:p><w:r><w:t>1. 求导 </w:t></w:r><m:oMath><m:f>
         <m:num><m:sSup><m:e><m:r><m:t>x</m:t></m:r></m:e>
         <m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup></m:num>
         <m:den><m:r><m:t>3</m:t></m:r></m:den></m:f></m:oMath></w:p>
        <w:p><w:r><w:t>答案：2x/3</w:t></w:r></w:p>
       </w:body></w:document>"""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("word/document.xml", document)
    question = preview(stream.getvalue(), "math.docx")["questions"][0]
    assert question["question"] == "求导 x^2/3"
    assert question["correct_answer"] == "2x/3"


def test_pdf_text_and_answer_key_can_span_pages():
    pymupdf = pytest.importorskip("pymupdf")
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "1. Choose a color.\nA. Red\nB. Three")
        doc.new_page().insert_text((72, 72), "2. 4 + 4 = ___\nAnswers\n1. A\n2. 8")
        rows = parse_exam(doc.tobytes(), "exam.PDF")
    first, second = [normalize_question(row) for _, row in rows]
    assert first["options"] == {"A": "Red", "B": "Three"}
    assert first["correct_answer"] == "A"
    assert second["question_type"] == "fill_blank"
    assert second["correct_answer"] == "8"


def test_pdf_with_builtin_cjk_font_preserves_questions_and_explanations():
    pymupdf = pytest.importorskip("pymupdf")
    paper = (
        "一、选择题\n1. 2 + 2 等于多少？\nA. 3 B. 4 C. 5\n答案：B\n解析：两个二相加等于四。\n"
        "2. 选出质数\nA、1 B、2 C、3\n答案：B、C"
    )
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), paper, fontname="china-s")
        result = preview(doc.tobytes(), "数学试卷.pdf")
    assert result["errors"] == []
    first, second = result["questions"]
    assert first["question"] == "2 + 2 等于多少？"
    assert first["explanation"] == "两个二相加等于四。"
    assert second["question"] == "选出质数"
    assert second["correct_answer"] == "B,C"


@pytest.mark.parametrize(
    ("data", "filename", "error"),
    [
        (b"1. private", "q.doc", "Word"),
        (b"1. fake", "q.pdf", "Invalid PDF"),
        (b"PK", "q.docx", "Word document"),
        (b"", "q.md", "non-empty"),
        (b"1. question\x00", "q.md", "Invalid exam text"),
        (b"Only a title", "q.md", "No numbered"),
        (b"x" * (MAX_BYTES + 1), "q.md", "5 MB"),
        (b"1. q\n" * (MAX_ROWS + 1), "q.md", "500 questions"),
        (b"1. q\n2. next\nAnswers\n3. A", "q.md", "does not match"),
        (b"1. q\n1. again\nAnswers\n1. B", "q.md", "does not match"),
        (b"1. q\nAnswers\n1. B 1. A", "q.md", "Repeated question number"),
        (b"1. q\n2. next\nAnswer key\nA B", "q.md", "Number the answers"),
    ],
    ids=[
        "doc",
        "bad-pdf",
        "bad-docx",
        "empty",
        "binary",
        "title",
        "size",
        "rows",
        "unknown-key",
        "ambiguous-key",
        "repeated-key",
        "unnumbered-key",
    ],
)
def test_invalid_exam_is_rejected_without_partial_data(data, filename, error):
    with pytest.raises(ValueError, match=error):
        parse_exam(data, filename)


def test_safe_word_reader_rejects_oversized_archive_and_entity_references():
    for xml, message in (
        (b" " * (30 * 1024 * 1024 + 1), "30 MB"),
        (b'<!DOCTYPE doc [<!ENTITY x "hidden">]><doc>&x;</doc>', "Word document"),
    ):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", xml)
        with pytest.raises(ValueError, match=message):
            parse_exam(stream.getvalue(), "q.docx")


@pytest.mark.parametrize(("encrypted", "message"), [(False, "OCR"), (True, "Unlock")])
def test_locked_and_textless_pdf_give_actionable_feedback(encrypted, message):
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    if encrypted:
        writer.encrypt("exam")
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(ValueError, match=message):
        parse_exam(buffer.getvalue(), "exam.pdf")


def test_file_limits_do_not_truncate_an_answer_key(monkeypatch):
    from deeptutor.services.practice import exam_import

    monkeypatch.setattr(exam_import, "_MAX_PAGES", 1)
    writer = PdfWriter()
    for _ in range(2):
        writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(ValueError, match="PDF pages"):
        parse_exam(buffer.getvalue(), "exam.pdf")
    monkeypatch.setattr(exam_import, "_MAX_CHARS", 8)
    with pytest.raises(ValueError, match="too much text"):
        parse_exam(b"1. Q\nAnswer: A", "exam.md")


def test_pdf_timeout_returns_a_user_facing_error_and_cleans_up(monkeypatch, tmp_path):
    from deeptutor.runtime import isolated_worker

    run = isolated_worker.run_in_isolated_process_sync

    def with_short_timeout(path, *args):
        return run(path, *args, timeout=0.001)

    monkeypatch.setattr(isolated_worker.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(isolated_worker, "run_in_isolated_process_sync", with_short_timeout)
    with pytest.raises(ValueError, match="timed out"):
        parse_exam(b"%PDF-invalid", "exam.pdf")
    assert not list(tmp_path.iterdir())


def test_question_errors_are_isolated_and_retain_ordinal():
    rows = parse_exam(
        "1. Good.\n2. Choose.\nA. One\nA. Two\n3. Last.\n答案：A\n参考答案：1. 1 3. B".encode(),
        "exam.md",
    )
    assert rows[0][1]["correct_answer"] == "1"
    assert [index for index, row in rows if isinstance(row, ValueError)] == [2, 3]
    assert "Repeated option" in str(rows[1][1])
    assert "Conflicting answers" in str(rows[2][1])
