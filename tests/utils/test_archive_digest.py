"""What the model is told about an attached ZIP."""

from __future__ import annotations

import base64
import io
import zipfile

import pytest

from deeptutor.utils.archive_digest import describe_zip
from deeptutor.utils.document_extractor import extract_documents_from_records


def _zip(files: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_skill_folders_and_playbooks_come_before_everything_else() -> None:
    digest = describe_zip(
        _zip(
            {
                "pack/README.md": "about the pack",
                "pack/one/scripts/run.py": "print('hi')",
                "pack/one/SKILL.md": "first playbook",
                "pack/two/SKILL.md": "second playbook",
            }
        ),
        max_chars=10_000,
    )

    assert "'pack/one', 'pack/two'" in digest
    order = ["first playbook", "second playbook", "Files (", "about the pack", "print('hi')"]
    positions = [digest.index(part) for part in order]
    assert positions == sorted(positions)


def test_binaries_are_listed_but_hidden_files_are_not() -> None:
    digest = describe_zip(
        _zip(
            {
                "logo.png": b"\x89PNG\x00",
                "notes.txt": b"text\x00with a null",
                ".git/config": "secret",
                "__MACOSX/._logo.png": "junk",
            }
        ),
        max_chars=10_000,
    )

    assert "2 files" in digest
    assert "- logo.png (5 B, name only)" in digest and "=== logo.png" not in digest
    assert "- notes.txt" in digest and "=== notes.txt" not in digest
    assert "secret" not in digest and "__MACOSX" not in digest
    assert "Agent Skill" not in digest


@pytest.mark.parametrize("encoding", ["utf-16", "utf-32"])
def test_digest_distinguishes_encoded_text_from_embedded_nulls(encoding: str) -> None:
    digest = describe_zip(
        _zip(
            {
                "notes.txt": "Lesson 1: 質量".encode(encoding),
                "binary.txt": "text\x00with a null".encode(encoding),
            }
        ),
        max_chars=10_000,
    )

    assert "=== notes.txt ===\nLesson 1: 質量" in digest
    assert "- binary.txt" in digest and "=== binary.txt" not in digest


def test_digest_stays_within_the_budget() -> None:
    files = {f"part-{index}.txt": "x" * 5_000 for index in range(20)}
    assert len(describe_zip(_zip(files), max_chars=3_000)) == 3_000


def test_zip_record_gets_text_and_a_broken_one_an_explanation() -> None:
    def record(name: str, data: bytes) -> dict[str, str]:
        return {"type": "file", "filename": name, "base64": base64.b64encode(data).decode()}

    texts, updated = extract_documents_from_records(
        [
            record("skill.zip", _zip({"SKILL.md": "do the thing"})),
            record("broken.zip", b"not a zip"),
            record("huge.zip", b"0" * 2_000),
        ],
        limits=(1_000, 10_000, 10_000, 10_000),
    )

    assert "do the thing" in updated[0]["extracted_text"]
    assert all(item["base64"] == "" for item in updated)
    assert "could not be read" in texts[1] and "ZIP" in texts[1]
    assert "could not be read" in texts[2] and "limit" in texts[2]


def test_not_a_zip_raises() -> None:
    with pytest.raises(zipfile.BadZipFile):
        describe_zip(b"nope", max_chars=100)
