"""Portable question content, with no session IDs, attachment URLs or review receipts."""

from __future__ import annotations

from collections.abc import Iterable
import csv
import hashlib
import io
import json
import re
from tempfile import SpooledTemporaryFile
from typing import Literal

from deeptutor.services.anki import ANKI_HEADERS, anki_row

ExportFormat = Literal["csv", "xlsx", "json", "md", "anki"]
EXPORT_TYPES = {
    "csv": ("text/csv", "csv"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    "json": ("application/json", "json"),
    "md": ("text/markdown", "md"),
    "anki": ("text/plain", "txt"),
}
_LETTERS = "ABCDEFGHIJ"
_COLUMNS = (
    "question",
    "question_type",
    *_LETTERS,
    "correct_answer",
    "explanation",
    "difficulty",
    "tags",
    "user_answer",
    "options",
    "source",
    "material_title",
    "is_correct",
    "result",
    "resolved",
    "created_at",
    "answer_pending",
    "escaped_fields",
)
# Cells in a workbook are typed as text, so nothing needs a formula guard.
_SHEET_COLUMNS = _COLUMNS[:-1]


def _table_row(item: dict) -> dict:
    # Keep ordinary A-J choices editable in the existing spreadsheet template.
    row = dict(item)
    options = row.pop("options")
    if options.keys() <= set(_LETTERS):
        row.update(options)
    else:
        row["options"] = json.dumps(options, ensure_ascii=False)
    tags = row["tags"]
    row["tags"] = (
        json.dumps(tags, ensure_ascii=False)
        if any(re.search(r"[,;，；]", tag) for tag in tags)
        else ",".join(tags)
    )
    return row


def _csv_row(item: dict) -> dict:
    row = _table_row(item)
    # Excel may interpret even a quoted field as a formula. Mark exactly the
    # fields we guarded so re-import also restores negative numbers and math.
    guarded = []
    for key, value in row.items():
        if isinstance(value, str) and (
            value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))
        ):
            row[key] = "'" + value
            guarded.append(key.lower())
    row["escaped_fields"] = " ".join(guarded)
    return row


def _new_sheet():
    from openpyxl import Workbook

    sheet = Workbook(write_only=True).create_sheet("Question Bank")
    sheet.append(_SHEET_COLUMNS)
    return sheet


def _sheet_row(sheet, item: dict) -> list:
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    row = _table_row(item)
    cells = []
    for value in map(row.get, _SHEET_COLUMNS):
        if isinstance(value, str):
            # Workbooks can't hold control characters, such as the form feed
            # that an unescaped "\frac" leaves in generated text.
            value = WriteOnlyCell(sheet, ILLEGAL_CHARACTERS_RE.sub("", value))
            # openpyxl reads "=..." as a formula and "#N/A" as an error.
            value.data_type = "s"
        cells.append(value)
    return cells


def _markdown(number: int, item: dict) -> str:
    """One question in the numbered layout that the exam importer reads."""
    options, answer = item["options"], item["correct_answer"]
    if options.keys() == {"T", "F"}:
        options, answer = {}, options.get(answer, answer)
    parts = [f"**{number}.** {item['question']}"]
    if options:
        parts.append("\n".join(f"- {key}. {value}" for key, value in options.items()))
    if answer:
        parts.append(f"**Answer:** {answer}")
    if item["explanation"]:
        parts.append(f"**Explanation:** {item['explanation']}")
    return "\n\n".join(parts) + "\n\n"


def _card(entry_id: int, item: dict) -> dict:
    options = [f"{key}. {value}" for key, value in item["options"].items()]
    answer = item["correct_answer"]
    keys = [key.strip() for key in answer.split(",")]
    if all(key in item["options"] for key in keys):
        answer = "\n".join(f"{key}. {item['options'][key]}" for key in keys)
    # A later edit updates the same Anki note, even when the bank entry's
    # content hash has changed. Local row numbers alone collide across stores.
    identity = f"question:{item['created_at']}:{entry_id}"
    return {
        "front": "\n".join([item["question"], *options]),
        "back": "\n\n".join(filter(None, [answer, item["explanation"]])),
        "page_title": "Question Bank",
        "card_id": hashlib.sha256(identity.encode()).hexdigest()[:20],
        "tags": item["tags"],
    }


def export_questions(rows: Iterable[dict], format: ExportFormat) -> SpooledTemporaryFile[bytes]:
    """Finish the database read before waiting on a slow client, spilling large banks to disk."""
    stream = SpooledTemporaryFile(max_size=2 * 1024 * 1024, mode="w+b")
    try:
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=_COLUMNS)
        sheet = None
        if format == "csv":
            writer.writeheader()
            stream.write(buffer.getvalue().encode("utf-8-sig"))
        elif format == "json":
            stream.write(b"[")
        elif format == "anki":
            stream.write(("\n".join(ANKI_HEADERS) + "\n").encode())
        count = 0
        for entry in rows:
            item = dict(entry)
            entry_id = item.pop("id")
            item["answer_pending"] = not bool(item["correct_answer"])
            if format == "csv":
                buffer.seek(0)
                buffer.truncate()
                writer.writerow(_csv_row(item))
                stream.write(buffer.getvalue().encode())
            elif format == "xlsx":
                sheet = sheet or _new_sheet()
                sheet.append(_sheet_row(sheet, item))
            elif format == "json":
                if count:
                    stream.write(b",")
                stream.write(json.dumps(item, ensure_ascii=False).encode())
            elif format == "md":
                stream.write(_markdown(count + 1, item).encode())
            else:
                stream.write((anki_row(_card(entry_id, item)) + "\n").encode())
            count += 1
        if not count:
            raise LookupError("No matching questions to export")
        if format == "json":
            stream.write(b"]\n")
        elif sheet is not None:
            sheet.parent.save(stream)
        stream.seek(0)
        return stream
    except Exception:
        stream.close()
        raise
