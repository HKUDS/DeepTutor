"""The shared byte-fitting helper keeps stored names writable on ext4."""

from __future__ import annotations

from deeptutor.utils.filenames import NAME_MAX_BYTES, fit_filename_bytes


def test_name_within_limit_is_returned_unchanged() -> None:
    name = "数学 讲义#1(最终版).pdf"

    assert fit_filename_bytes(name, suffix=".pdf") == name


def test_exactly_255_bytes_is_returned_unchanged() -> None:
    cjk_boundary = "课" * 85  # 85 * 3 = NAME_MAX_BYTES
    ascii_boundary = "a" * 251 + ".pdf"  # 251 + 4 = NAME_MAX_BYTES

    assert len(cjk_boundary.encode("utf-8")) == NAME_MAX_BYTES
    assert fit_filename_bytes(cjk_boundary) == cjk_boundary
    assert len(ascii_boundary.encode("utf-8")) == NAME_MAX_BYTES
    assert fit_filename_bytes(ascii_boundary, suffix=".pdf") == ascii_boundary


def test_long_cjk_stem_is_cut_to_the_byte_limit_keeping_the_extension() -> None:
    name = "课" * 200 + ".pdf"  # 604 UTF-8 bytes

    stored = fit_filename_bytes(name, suffix=".pdf")

    assert len(name.encode("utf-8")) == 604
    assert len(stored.encode("utf-8")) <= NAME_MAX_BYTES
    assert stored == "课" * 83 + ".pdf"
    assert name.startswith(stored[: -len(".pdf")])


def test_compound_extension_is_preserved_in_full() -> None:
    name = "课" * 200 + ".docling.json"

    stored = fit_filename_bytes(name, suffix=".docling.json")

    assert stored.endswith(".docling.json")
    assert len(stored.encode("utf-8")) <= NAME_MAX_BYTES
    assert name.startswith(stored[: -len(".docling.json")])


def test_byte_cut_never_splits_a_multibyte_character() -> None:
    name = "a" * 10 + "课" * 100 + ".pdf"

    stored = fit_filename_bytes(name, suffix=".pdf")

    # The 251-byte stem budget lands inside a CJK sequence; the stray byte
    # is dropped whole instead of being emitted as a broken character.
    assert stored == "a" * 10 + "课" * 80 + ".pdf"
    assert len(stored.encode("utf-8")) == 254
