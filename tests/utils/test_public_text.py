from __future__ import annotations

import pytest

from deeptutor.utils.public_text import lines_with_keys, remove_keys


@pytest.mark.parametrize(
    "key",
    [
        "sk-" + "proj-abcdefghijklmnop1234",
        "ghp" + "_abcdefghijklmnop1234",
        "AIza" + "SyA1234567890abcdefghij",
        "AKIA" + "IOSFODNN7EXAMPLE",
        "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIE\n-----END RSA " + "PRIVATE KEY-----",
        "-----BEGIN " + "PRIVATE KEY-----\ncut off",
    ],
)
def test_keys_are_found_and_removed(key: str) -> None:
    text = f"first line\nkey: {key}"
    assert remove_keys(text) == "first line\nkey: [removed key]"
    assert lines_with_keys(text) == [2]


@pytest.mark.parametrize(
    "text",
    [
        "skill-creator-for-every-teacher-2",
        "sk-your-api-key-goes-here-please",
        "risk-assessment-of-tasks-2026-draft",
        "Authorization: Bearer YOUR_TOKEN_GOES_HERE",
    ],
)
def test_ordinary_text_is_left_alone(text: str) -> None:
    assert remove_keys(text) == text
    assert lines_with_keys(text) == []
