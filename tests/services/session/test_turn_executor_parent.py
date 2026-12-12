from __future__ import annotations

from deeptutor.services.session.turns.executor import normalize_branch_parent


def test_opaque_pocketbase_parent_is_preserved() -> None:
    assert normalize_branch_parent("pb0001") == (True, "pb0001")
    assert normalize_branch_parent("00123") == (True, "00123")
    assert normalize_branch_parent("1_23") == (True, "1_23")


def test_numeric_parent_strings_still_become_rowids() -> None:
    assert normalize_branch_parent("12") == (True, 12)
    assert normalize_branch_parent(12) == (True, 12)


def test_missing_or_empty_parent_falls_back_to_auto_append() -> None:
    assert normalize_branch_parent(None) == (True, None)
    assert normalize_branch_parent("") == (False, None)
    assert normalize_branch_parent("   ") == (False, None)
    assert normalize_branch_parent(True) == (False, None)
