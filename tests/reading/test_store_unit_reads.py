"""Batch unit reads resolve the catalog manifest once instead of once per unit."""

from __future__ import annotations

import itertools
from pathlib import Path
import sqlite3
from unittest.mock import patch

import pytest

from deeptutor.reading.catalog_models import IngestionStatus, SourceKind
from deeptutor.reading.catalog_store import ReadingCatalogStore
from deeptutor.reading.models import MaterialNotFound, ReadingError
from deeptutor.reading.service import search_material, verify_quote
from deeptutor.reading.store import ReadingStore

CONTENT_ID = "abcdef0123456789"
ALIAS_ID = "rm_0123456789ab"


def _store_with_catalog(
    tmp_path: Path,
    unit_count: int = 120,
    *,
    alias: bool = True,
) -> tuple[ReadingStore, str, list[str]]:
    root = tmp_path / "materials"
    catalog = ReadingCatalogStore(root)
    store = ReadingStore(root)
    units = [
        f"第 {i} 页：传热学第 {i % 9 + 1} 讲，傅里叶定律与热传导微分方程，热阻 {i}。".strip()
        for i in range(1, unit_count + 1)
    ]
    store.ingest_units(
        CONTENT_ID,
        filename="heat-transfer.pdf",
        units=units,
        unit="page",
    )
    material_id = ALIAS_ID if alias else CONTENT_ID
    catalog.upsert_material(
        content_id=CONTENT_ID,
        material_id=material_id,
        filename="heat-transfer.pdf",
        title="传热学复习讲义",
        source_kind=SourceKind.FILE,
        mime="text/markdown",
        render_mode="text",
        status=IngestionStatus.READY,
    )
    return store, material_id, units


@pytest.mark.parametrize("alias", [True, False])
def test_iter_units_resolves_manifest_and_catalog_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    alias: bool,
) -> None:
    store, material_id, units = _store_with_catalog(tmp_path, alias=alias)
    if alias:
        # Ensure the fixture exercises catalog alias -> shared content directory mapping.
        assert store._dir(material_id) == tmp_path / "materials" / CONTENT_ID

    real_connect = sqlite3.connect
    connect_calls = 0

    def tracking_connect(*args, **kwargs):
        nonlocal connect_calls
        connect_calls += 1
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", tracking_connect)
    with patch.object(store, "_load_manifest", wraps=store._load_manifest) as manifest_spy:
        rows = list(store.iter_units(material_id))

    assert rows == list(enumerate(units, start=1))
    assert manifest_spy.call_count == 1
    assert connect_calls <= 5


def test_read_units_matches_per_unit_reads_with_one_manifest_load(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, material_id, units = _store_with_catalog(tmp_path, unit_count=60)
    locators = [0, 1, 3, 3, 7, 20, 60, 61, -2]

    expected_rows, expected_truncated = store.read_units(material_id, locators, max_chars=10_000)
    budget_rows, budget_truncated = store.read_units(material_id, [1, 2, 3, 4], max_chars=12)

    real_connect = sqlite3.connect
    connect_calls = 0

    def tracking_connect(*args, **kwargs):
        nonlocal connect_calls
        connect_calls += 1
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", tracking_connect)
    with patch.object(store, "_load_manifest", wraps=store._load_manifest) as manifest_spy:
        rows, truncated = store.read_units(material_id, locators, max_chars=10_000)
        assert manifest_spy.call_count == 1
        assert connect_calls <= 5

    assert (rows, truncated) == (expected_rows, expected_truncated)
    assert rows == [(loc, store.unit_text(material_id, loc)) for loc in (1, 3, 7, 20, 60)]
    assert budget_truncated is True

    with patch.object(store, "_load_manifest", wraps=store._load_manifest) as manifest_spy:
        assert store.read_units(material_id, [1, 2, 3, 4], max_chars=12) == (
            budget_rows,
            budget_truncated,
        )
        assert manifest_spy.call_count == 1


def test_search_and_quote_verification_keep_hits_with_constant_catalog_opens(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, material_id, _units = _store_with_catalog(tmp_path, unit_count=120)
    # Put an HTML-escaped quote on the last unit so quote verification falls back
    # to a decoded full-material scan (two iter_units passes on dev).
    directory = store._dir(material_id)
    last_unit = directory / "units" / f"{120:04d}.txt"
    last_unit.write_text("特殊边界条件满足 P(B)>0 时成立。", encoding="utf-8")

    connect_calls = 0
    real_connect = sqlite3.connect

    def tracking_connect(*args, **kwargs):
        nonlocal connect_calls
        connect_calls += 1
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", tracking_connect)
    quote = verify_quote(store, material_id, 1, "P(B)&gt;0")
    hits = search_material(store, material_id, "特殊边界条件").hits

    assert quote.verified is True
    assert quote.found_locator == 120
    assert quote.quote == "P(B)>0"
    assert hits and hits[0].locator == 120
    # Before the fix this path opened the catalog well over 700 times for 120 units.
    assert connect_calls <= 20


def test_unit_read_errors_and_missing_files_match_unit_text(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, material_id, units = _store_with_catalog(tmp_path, unit_count=10)
    directory = store._dir(material_id)
    (directory / "units" / "0002.txt").unlink()

    assert store.unit_text(material_id, 2) == ""
    assert list(itertools.islice(store.iter_units(material_id), 3)) == [
        (1, units[0]),
        (2, ""),
        (3, units[2]),
    ]
    rows, truncated = store.read_units(material_id, [1, 2, 3])
    assert rows == [(1, units[0]), (2, ""), (3, units[2])]
    assert truncated is False

    for bad_locator in (0, 11):
        with pytest.raises(ReadingError, match="out of range") as unit_exc:
            store.unit_text(material_id, bad_locator)
        assert str(bad_locator) in str(unit_exc.value)
    assert store.read_units(material_id, [0, 11]) == ([], True)
    assert store.read_units(material_id, []) == ([], False)

    target = directory / "units" / "0003.txt"
    real_read_text = Path.read_text

    def failing_read_text(self: Path, *args, **kwargs):
        if self == target:
            raise PermissionError("locked by another process")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", failing_read_text)
    with pytest.raises(ReadingError) as single_exc:
        store.unit_text(material_id, 3)
    with pytest.raises(ReadingError) as read_exc:
        store.read_units(material_id, [1, 3])
    with pytest.raises(ReadingError) as iter_exc:
        list(store.iter_units(material_id))

    assert str(single_exc.value) == str(read_exc.value) == str(iter_exc.value)
    assert "could not read" in str(single_exc.value)


def test_iter_units_stays_lazy_until_first_next(tmp_path: Path) -> None:
    store = ReadingStore(tmp_path / "materials")
    stream = store.iter_units("00000000deadbeef")
    with pytest.raises(MaterialNotFound):
        next(stream)
