"""Which question-bank tags sit on the tag bar, stored per account."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deeptutor.coco.bank_pins import MAX_PINS, load_pins, pins_path, save_pins


class _Paths:
    def __init__(self, root: Path) -> None:
        self.root = root

    def get_workspace_dir(self) -> Path:
        return self.root / "workspace"


def test_path_is_in_the_accounts_coco_folder(tmp_path: Path) -> None:
    assert pins_path(_Paths(tmp_path)) == tmp_path / "workspace" / "coco" / "bank_pins.json"


def test_nothing_pinned_when_no_file(tmp_path: Path) -> None:
    assert load_pins(tmp_path / "bank_pins.json") == []


def test_save_keeps_order_and_drops_repeats(tmp_path: Path) -> None:
    path = tmp_path / "coco" / "bank_pins.json"
    assert save_pins(path, [5, 2, 5, 9]) == [5, 2, 9]
    assert load_pins(path) == [5, 2, 9]
    assert json.loads(path.read_text(encoding="utf-8")) == {"pinned": [5, 2, 9]}


@pytest.mark.parametrize("bad", [[0], [-1], [True], ["3"], [1.5]])
def test_save_rejects_bad_ids(tmp_path: Path, bad: list) -> None:
    with pytest.raises(ValueError):
        save_pins(tmp_path / "p.json", bad)


def test_save_rejects_too_many(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        save_pins(tmp_path / "p.json", list(range(1, MAX_PINS + 2)))


@pytest.mark.parametrize(
    "text", ["not json", '{"pinned": "x"}', "[1,2]", '{"pinned": [1, "a", 0, 2]}']
)
def test_damaged_file_reads_as_valid_ids_only(tmp_path: Path, text: str) -> None:
    path = tmp_path / "bank_pins.json"
    path.write_text(text, encoding="utf-8")
    assert load_pins(path) in ([], [1, 2])
