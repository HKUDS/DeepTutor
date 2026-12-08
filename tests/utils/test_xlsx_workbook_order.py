"""XLSX fallback extraction follows the workbook, not worksheet filenames."""

import io
import zipfile

import pytest

from deeptutor.utils import document_extractor


def _workbook(*, metadata: bool = True, relationships: bool = True, target_mode: str = "") -> bytes:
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
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="Summary" sheetId="42" r:id="rSummary"/>'
                '<sheet name="Raw data" sheetId="7" r:id="rData"/></sheets></workbook>',
            )
        if relationships:
            archive.writestr(
                "xl/_rels/workbook.xml.rels",
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rData" Target="/xl/worksheets/sheet2.xml" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"/>'
                '<Relationship Id="rSummary" Target="worksheets/summary.xml" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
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


@pytest.mark.parametrize("missing", ["metadata", "relationships"])
def test_metadata_free_archives_keep_numeric_sheet_fallback(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.setattr(document_extractor, "load_workbook", None)

    text = document_extractor.extract_text_from_bytes("study.xlsx", _workbook(**{missing: False}))

    assert text == (
        "--- Sheet: sheet1 ---\nUnreferenced worksheet\n\n--- Sheet: sheet2 ---\nRaw measurements"
    )


STRICT_SPREADSHEET_NS = "http://purl.oclc.org/ooxml/spreadsheetml/main"
STRICT_RELATIONSHIP_NS = "http://purl.oclc.org/ooxml/officeDocument/relationships"
PACKAGE_RELATIONSHIP_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"


def _strict_workbook() -> bytes:
    """A Strict Open XML workbook: same parts, different relationship namespace."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            f'<Types xmlns="{CONTENT_TYPES_NS}">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{STRICT_SPREADSHEET_NS}" xmlns:r="{STRICT_RELATIONSHIP_NS}">'
            '<sheets><sheet name="Budget" sheetId="42" r:id="rBudget"/>'
            '<sheet name="Notes" sheetId="7" r:id="rNotes"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{PACKAGE_RELATIONSHIP_NS}">'
            '<Relationship Id="rNotes" Target="worksheets/notes.xml" '
            f'Type="{STRICT_RELATIONSHIP_NS}/worksheet"/>'
            '<Relationship Id="rBudget" Target="/xl/worksheets/budget.xml" '
            f'Type="{STRICT_RELATIONSHIP_NS}/worksheet"/>'
            "</Relationships>",
        )
        for member, text in (
            ("sheet1.xml", "Unreferenced worksheet"),
            ("budget.xml", "Rent and utilities"),
            ("notes.xml", "Reviewed by finance"),
        ):
            archive.writestr(
                f"xl/worksheets/{member}",
                f'<worksheet xmlns="{STRICT_SPREADSHEET_NS}">'
                '<sheetData><row r="1"><c r="A1" t="inlineStr">'
                f"<is><t>{text}</t></is></c></row></sheetData></worksheet>",
            )
    return buffer.getvalue()


def test_strict_open_xml_resolves_sheets_through_its_relationship_namespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(document_extractor, "load_workbook", None)

    text = document_extractor.extract_text_from_bytes("strict.xlsx", _strict_workbook())

    assert text == (
        "--- Sheet: Budget ---\nRent and utilities\n\n--- Sheet: Notes ---\nReviewed by finance"
    )


def test_strict_open_xml_without_relationships_still_falls_back_to_part_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(document_extractor, "load_workbook", None)
    data = _strict_workbook()
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(buffer, "w") as target:
        for item in source.infolist():
            if item.filename != "xl/_rels/workbook.xml.rels":
                target.writestr(item, source.read(item.filename))

    text = document_extractor.extract_text_from_bytes("strict.xlsx", buffer.getvalue())

    # Without relationships only the numeric part names are recoverable, and the
    # document must not be dropped entirely the way a Strict workbook used to be.
    assert text == "--- Sheet: sheet1 ---\nUnreferenced worksheet"
