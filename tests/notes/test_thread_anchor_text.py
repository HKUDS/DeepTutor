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
