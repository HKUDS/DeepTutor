"""XLSX fallback extraction follows the workbook, not worksheet filenames."""

import io
import zipfile

import pytest

from deeptutor.utils import document_extractor

TRANSITIONAL_RELATIONSHIP_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
STRICT_RELATIONSHIP_NS = "http://purl.oclc.org/ooxml/officeDocument/relationships"


def _workbook(
    *,
    metadata: bool = True,
    relationships: bool = True,
    target_mode: str = "",
    strict: bool = False,
) -> bytes:
    relationship_ns = STRICT_RELATIONSHIP_NS if strict else TRANSITIONAL_RELATIONSHIP_NS
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            "</Types>",
        )
        if metadata:
            archive.writestr(
                "xl/workbook.xml",
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                f'xmlns:r="{relationship_ns}">'
                '<sheets><sheet name="Summary" sheetId="42" r:id="rSummary"/>'
                '<sheet name="Raw data" sheetId="7" r:id="rData"/></sheets></workbook>',
            )
        if relationships:
            archive.writestr(
                "xl/_rels/workbook.xml.rels",
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rData" Target="/xl/worksheets/sheet2.xml" '
                f'Type="{relationship_ns}/worksheet"/>'
                '<Relationship Id="rSummary" Target="worksheets/summary.xml" '
                f'Type="{relationship_ns}/worksheet" '
                f"{target_mode}/>"
                "</Relationships>",
            )
        for member, text in (
            ("sheet1.xml", "Unreferenced worksheet"),
            ("sheet2.xml", "Raw measurements"),
            ("summary.xml", "Study summary"),
        ):
            archive.writestr(
                f"xl/worksheets/{member}",
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<sheetData><row r="1"><c r="A1" t="inlineStr">'
                f"<is><t>{text}</t></is></c></row></sheetData></worksheet>",
            )
    return buffer.getvalue()


def test_fallback_resolves_sheet_names_and_order_through_relationships(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openpyxl import load_workbook

    data = _workbook()
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        assert workbook.sheetnames == ["Summary", "Raw data"]
        assert [sheet["A1"].value for sheet in workbook] == ["Study summary", "Raw measurements"]
    finally:
        workbook.close()
    monkeypatch.setattr(document_extractor, "load_workbook", None)

    text = document_extractor.extract_text_from_bytes("study.xlsx", data)

    assert text == (
        "--- Sheet: Summary ---\nStudy summary\n\n--- Sheet: Raw data ---\nRaw measurements"
    )


def test_fallback_skips_external_sheet_relationships(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(document_extractor, "load_workbook", None)

    text = document_extractor.extract_text_from_bytes(
        "study.xlsx", _workbook(target_mode='TargetMode="External"')
    )

    assert text == "--- Sheet: Raw data ---\nRaw measurements"


def test_metadata_free_archive_scans_numeric_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a workbook part there is nothing to order or name the sheets by."""
    monkeypatch.setattr(document_extractor, "load_workbook", None)

    text = document_extractor.extract_text_from_bytes("study.xlsx", _workbook(metadata=False))

    assert text == (
        "--- Sheet: sheet1 ---\nUnreferenced worksheet\n\n--- Sheet: sheet2 ---\nRaw measurements"
    )


def test_workbook_without_relationships_keeps_declared_titles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing rels file names the sheets from the workbook, by declaration order.

    Excel writes worksheet parts as ``sheetN.xml`` in workbook order, so the
    ordinal still points at the declared sheet. Guessing by filename instead
    would lose the real titles and pull in parts the workbook never listed.
    """
    monkeypatch.setattr(document_extractor, "load_workbook", None)

    text = document_extractor.extract_text_from_bytes("study.xlsx", _workbook(relationships=False))

    assert text == (
        "--- Sheet: Summary ---\nUnreferenced worksheet\n\n"
        "--- Sheet: Raw data ---\nRaw measurements"
    )


def test_strict_open_xml_resolves_sheet_names_and_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Strict package declares the same r:id in a different namespace.

    Reading only the Transitional namespace dropped every sheet and returned an
    empty document for a workbook that opens fine in Excel.
    """
    monkeypatch.setattr(document_extractor, "load_workbook", None)

    text = document_extractor.extract_text_from_bytes("strict.xlsx", _workbook(strict=True))

    assert text == (
        "--- Sheet: Summary ---\nStudy summary\n\n--- Sheet: Raw data ---\nRaw measurements"
    )


def test_strict_workbook_without_relationships_keeps_declared_titles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(document_extractor, "load_workbook", None)

    text = document_extractor.extract_text_from_bytes(
        "strict.xlsx", _workbook(strict=True, relationships=False)
    )

    assert text == (
        "--- Sheet: Summary ---\nUnreferenced worksheet\n\n"
        "--- Sheet: Raw data ---\nRaw measurements"
    )


def test_declared_sheets_that_cannot_be_located_do_not_read_orphans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A workbook that declares sheets never falls back to unreferenced parts.

    The only declared sheet here points at a part that is absent from the
    package, while ``sheet2.xml`` exists but is not listed by the workbook —
    a leftover from a deleted sheet. Reading it would surface a sheet the
    workbook does not have.
    """
    monkeypatch.setattr(document_extractor, "load_workbook", None)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        archive.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            f'xmlns:r="{TRANSITIONAL_RELATIONSHIP_NS}">'
            '<sheets><sheet name="Missing" sheetId="1" r:id="rMissing"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rMissing" Target="worksheets/gone.xml" '
            f'Type="{TRANSITIONAL_RELATIONSHIP_NS}/worksheet"/>'
            "</Relationships>",
        )
        archive.writestr(
            "xl/worksheets/sheet2.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData><row r="1"><c r="A1" t="inlineStr">'
            "<is><t>orphan leftover</t></is></c></row></sheetData></worksheet>",
        )

    # The declared sheet cannot be located, so nothing is extractable: the
    # unreferenced part must not be read to fill the gap.
    with pytest.raises(document_extractor.EmptyDocumentError):
        document_extractor.extract_text_from_bytes("orphan.xlsx", buffer.getvalue())
