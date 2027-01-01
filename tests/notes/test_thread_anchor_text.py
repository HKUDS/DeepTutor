from deeptutor.notes.threads import block_text


def _text(value: str) -> dict:
    return {"type": "text", "text": value, "styles": {}}


def test_block_text_keeps_link_text() -> None:
    block = {
        "id": "a",
        "type": "paragraph",
        "content": [
            _text("Read the "),
            {
                "type": "link",
                "href": "https://example.org",
                "content": [_text("official docs")],
            },
            _text(" first."),
        ],
    }
    assert block_text(block) == "Read the official docs first."


def test_block_text_of_a_link_only_block_is_not_empty() -> None:
    block = {
        "id": "a",
        "type": "paragraph",
        "content": [
            {"type": "link", "href": "https://example.org", "content": [_text("Syllabus")]}
        ],
    }
    assert block_text(block) == "Syllabus"


def test_block_text_still_reads_page_link_titles() -> None:
    block = {
        "id": "a",
        "type": "paragraph",
        "content": [{"type": "pageLink", "props": {"pageId": "ab12cd34", "title": "Week 1"}}],
    }
    assert block_text(block) == "Week 1"


def test_block_text_keeps_inline_math_and_dates() -> None:
    formula = {"type": "inlineMath", "props": {"formula": r"\pi r^2"}}
    date = {"type": "noteDate", "props": {"date": "2027-01-10"}}

    def paragraph(*content: dict) -> dict:
        return {"id": "a", "type": "paragraph", "content": list(content)}

    assert (
        block_text(paragraph(_text("The area is "), formula, _text(" for radius r.")))
        == r"The area is $\pi r^2$ for radius r."
    )
    assert block_text(paragraph(_text("Exam on "), date, _text("."))) == "Exam on 2027-01-10."
    assert block_text(paragraph(formula)) == r"$\pi r^2$"
