"""Question bank export: CSV and XLSX the importer reads back, and Markdown."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import re
from typing import Any

from deeptutor.services.practice.importing import TYPES

OPTION_LETTERS = "ABCDEFGHIJ"
LEADING = ["question", "question_type"]
TRAILING = ["correct_answer", "explanation", "difficulty", "tags", "user_answer"]
# Review state for the learner's own records; the importer ignores these columns.
REVIEW = ["is_correct", "resolved", "created_at"]
# The question generator's own types, mapped to the importer's.
GENERATOR_TYPES = {
    "concept": "true_false",
    "fill_in_blank": "fill_blank",
}


def import_type(entry: dict[str, Any]) -> str:
    """The importer's type for an entry, so a re-import accepts it."""
    raw = str(entry.get("question_type") or "").strip().lower()
    if raw in GENERATOR_TYPES:
        return GENERATOR_TYPES[raw]
    options = entry.get("options") or {}
    if raw == "choice" or (raw not in TYPES and options):
        keys = [k for k in re.split(r"[,;，；\s]+", str(entry.get("correct_answer") or "")) if k]
        return "multi_choice" if len(keys) > 1 else "single_choice"
    return TYPES.get(raw, "short_answer")


def _tags(entry: dict[str, Any]) -> str:
    return ",".join(c["name"] for c in entry.get("categories") or [] if c.get("name"))


def _timestamp(value: float | None) -> str:
    if not value:
        return ""
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def table(entries: list[dict[str, Any]]) -> list[list[str]]:
    """Header plus one row per entry, in the import template's columns."""
    letters = [
        letter
        for letter in OPTION_LETTERS
        if any(letter in (entry.get("options") or {}) for entry in entries)
    ]
    rows = [LEADING + letters + TRAILING + REVIEW]
    for entry in entries:
        options = entry.get("options") or {}
        rows.append(
            [
                str(entry.get("question") or ""),
                import_type(entry),
                *(str(options.get(letter, "")) for letter in letters),
                # As stored: the importer reads every true/false spelling it
                # accepts, and rejects (rather than guesses) anything else.
                str(entry.get("correct_answer") or ""),
                str(entry.get("explanation") or ""),
                str(entry.get("difficulty") or ""),
                _tags(entry),
                str(entry.get("user_answer") or ""),
                "true" if entry.get("is_correct") else "false",
                "true" if entry.get("resolved") else "false",
                _timestamp(entry.get("created_at")),
            ]
        )
    return rows


def to_csv(entries: list[dict[str, Any]]) -> bytes:
    output = io.StringIO(newline="")
    csv.writer(output).writerows(table(entries))
    return output.getvalue().encode("utf-8-sig")


def to_xlsx(entries: list[dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    for row in table(entries):
        sheet.append(row)
    # openpyxl stores a string starting with "=" as a formula. Keep every cell
    # as text: the importer rejects formulas, and exported question text must
    # never run as one in a spreadsheet.
    for cells in sheet.iter_rows():
        for cell in cells:
            if cell.data_type == "f":
                cell.data_type = "s"
    output = io.BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


def to_markdown(entries: list[dict[str, Any]]) -> bytes:
    if not entries:
        return "# Question bank\n\nNo questions to export.\n".encode()
    parts = ["# Question bank\n"]
    for number, entry in enumerate(entries, 1):
        lines = [f"## {number}. {entry.get('question') or ''}", ""]
        if options := entry.get("options"):
            lines += [f"- **{key}.** {text}" for key, text in options.items()]
            lines.append("")
        lines.append(f"**Answer:** {entry.get('correct_answer') or ''}")
        if entry.get("explanation"):
            lines += ["", f"**Explanation:** {entry['explanation']}"]
        if entry.get("user_answer"):
            lines += ["", f"**My answer:** {entry['user_answer']}"]
        if tags := _tags(entry):
            lines += ["", f"**Tags:** {tags}"]
        parts.append("\n".join(lines) + "\n")
    return "\n".join(parts).encode()


FORMATS = {
    "csv": (to_csv, "text/csv; charset=utf-8"),
    "xlsx": (
        to_xlsx,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ),
    "md": (to_markdown, "text/markdown; charset=utf-8"),
}
