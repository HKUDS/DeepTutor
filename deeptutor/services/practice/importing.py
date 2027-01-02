"""Bounded, non-executing question imports and shared authoring validation."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import zipfile

from deeptutor.core.assessment import ASSESSMENT_RESULTS

from .exam_import import EXAM_EXTENSIONS, parse_exam

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 500
MAX_CELL = 20000
MAX_COLUMNS = 64
DELIMITERS = ",;\t"
ALIASES = {
    "question": ("question", "题目", "题干"),
    "question_type": ("question_type", "type", "题型"),
    "correct_answer": ("correct_answer", "answer", "答案", "正确答案"),
    "explanation": ("explanation", "解析"),
    "difficulty": ("difficulty", "难度"),
    "tags": ("tags", "标签", "分类"),
    "user_answer": ("user_answer", "我的答案", "作答"),
    "options": ("options", "选项"),
}
TYPES = {
    "single_choice": "single_choice",
    "multiple_choice": "single_choice",
    "mcq": "single_choice",
    "单选": "single_choice",
    "单选题": "single_choice",
    "multi_choice": "multi_choice",
    "multiple_select": "multi_choice",
    "多选": "multi_choice",
    "多选题": "multi_choice",
    "true_false": "true_false",
    "tf": "true_false",
    "judgement": "true_false",
    "判断": "true_false",
    "判断题": "true_false",
    "fill_blank": "fill_blank",
    "fill_in_blank": "fill_blank",
    "fill_in_the_blank": "fill_blank",
    "cloze": "fill_blank",
    "填空": "fill_blank",
    "填空题": "fill_blank",
    "short_answer": "short_answer",
    "short": "short_answer",
    "简答": "short_answer",
    "简答题": "short_answer",
    "essay": "short_answer",
    "free_response": "short_answer",
    "written": "short_answer",
    "coding": "short_answer",
    "code": "short_answer",
    "programming": "short_answer",
    "qualitative": "short_answer",
    "open": "short_answer",
    "open_ended": "short_answer",
    "open_response": "short_answer",
    "concept": "true_false",
}


def _cell(value: object) -> str:
    text = "" if value is None else str(value).strip()
    if len(text) > MAX_CELL:
        raise ValueError("A cell exceeds 20,000 characters")
    return text


def _header_delimiter(sample: str) -> str | None:
    """Only trust a delimiter that uniquely exposes both required columns."""
    matches = []
    for sep in DELIMITERS:
        rows = csv.reader(io.StringIO(sample, newline=""), delimiter=sep, skipinitialspace=True)
        header = {cell.strip().lower() for cell in next(rows, [])}
        if all(header.intersection(ALIASES[key]) for key in ("question", "correct_answer")):
            matches.append(sep)
    return matches[0] if len(matches) == 1 else None


def parse_rows(
    data: bytes, filename: str, *, skip_invalid: bool = False
) -> list[tuple[int, dict | ValueError]]:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Choose a non-empty file up to 5 MB")
    suffix = Path(filename).suffix.lower()
    if suffix in EXAM_EXTENSIONS:
        return parse_exam(data, filename)
    row_errors: dict[int, ValueError] = {}
    if suffix == ".json":
        rows = json.loads(data.decode("utf-8-sig"))
        if not isinstance(rows, list) or (
            not skip_invalid and any(not isinstance(row, dict) for row in rows)
        ):
            raise ValueError("JSON must contain an array of question objects")
        if len(rows) > MAX_ROWS:
            raise ValueError("Import at most 500 questions at a time")
        return [
            (n, row if isinstance(row, dict) else ValueError("Expected a question object"))
            for n, row in enumerate(rows, 1)
        ]
    if suffix in {".csv", ".tsv"}:
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = data.decode("gb18030")
        # Punctuation in a question (e.g. "a, 'b', c") can fool Sniffer.
        # Constrain its delimiter when the header identifies one unambiguously.
        sample = content[:8192]
        header_delimiter = _header_delimiter(sample)
        # Only the delimiter and leading-space handling come from the sniffer.
        # Its quoting guesses only see the sample: it turns off doubled-quote
        # escapes when the sample has none and can take an apostrophe in the
        # text for the quote character, which splits later rows mid-cell.
        try:
            sniffed = csv.Sniffer().sniff(sample, delimiters=header_delimiter or DELIMITERS)
            delimiter, skip_space = sniffed.delimiter, sniffed.skipinitialspace
        except csv.Error:
            delimiter = header_delimiter or ("\t" if suffix == ".tsv" else ",")
            skip_space = False
        rows = []
        try:
            for row in csv.reader(
                io.StringIO(content, newline=""),
                csv.excel,
                delimiter=delimiter,
                skipinitialspace=skip_space,
            ):
                if len(row) > MAX_COLUMNS:
                    raise ValueError("Import at most 64 columns at a time")
                rows.append(row)
                if len(rows) > MAX_ROWS + 1:
                    raise ValueError("Import at most 500 questions at a time")
        except csv.Error as exc:
            raise ValueError("Invalid CSV data or a cell exceeds the supported size") from exc
    elif suffix == ".xlsx":
        from openpyxl import load_workbook

        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 30 * 1024 * 1024:
                raise ValueError("The expanded workbook exceeds 30 MB")
            if len(archive.infolist()) > 2000:
                raise ValueError("The workbook contains too many parts")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            sheet = book.active
            if sheet is None or not any(ws is sheet for ws in book.worksheets):
                sheet = book.worksheets[0] if book.worksheets else None
            if sheet is None:
                raise ValueError("The workbook has no active worksheet")
            if (sheet.max_column or 0) > MAX_COLUMNS:
                raise ValueError("Import at most 64 columns at a time")
            rows = []
            for cells in sheet.iter_rows():
                if len(cells) > MAX_COLUMNS:
                    raise ValueError("Import at most 64 columns at a time")
                if any(cell.data_type == "f" for cell in cells):
                    error = ValueError("Replace spreadsheet formulas with values before importing")
                    if not rows or not skip_invalid:
                        raise error
                    row_errors[len(rows) + 1] = error
                rows.append([cell.value for cell in cells])
                if len(rows) > MAX_ROWS + 1:
                    raise ValueError("Import at most 500 questions at a time")
        finally:
            book.close()
    else:
        raise ValueError("Supported formats: XLSX, CSV, TSV, JSON, PDF, DOCX and Markdown")
    if not rows:
        raise ValueError("The file is empty")
    headers = [_cell(value).lower() for value in rows[0]]
    nonempty = [header for header in headers if header]
    if len(nonempty) != len(set(nonempty)):
        raise ValueError("Column names must be unique")
    if len(rows) > MAX_ROWS + 1:
        raise ValueError("Import at most 500 questions at a time")
    result: list[tuple[int, dict | ValueError]] = []
    for n, values in enumerate(rows[1:], 2):
        if n in row_errors:
            result.append((n, row_errors[n]))
            continue
        try:
            if not any(_cell(value) for value in values):
                continue
            if any(_cell(value) for value in values[len(headers) :]):
                raise ValueError("Row has more values than column names")
            record = dict(zip(headers, values, strict=False))
            # Only undo spreadsheet guards explicitly marked by our CSV writer.
            for key in str(record.get("escaped_fields", "")).split():
                value = record.get(key)
                if isinstance(value, str) and value.startswith("'"):
                    record[key] = value[1:]
            result.append((n, record))
        except ValueError as exc:
            if not skip_invalid:
                raise
            result.append((n, exc))
    return result


def normalize_question(
    raw: dict, *, allow_missing_answer: bool = False, prefer_multi_labels: bool = False
) -> dict:
    row = {str(key).strip().lower(): value for key, value in raw.items()}
    fields = {key: next((row[a] for a in names if a in row), "") for key, names in ALIASES.items()}
    question, answer = _cell(fields["question"]), _cell(fields["correct_answer"])
    if not question or (not answer and not allow_missing_answer):
        raise ValueError("Question and correct answer are required")
    options = fields["options"] or {}
    if isinstance(options, str):
        options = json.loads(options)
    if isinstance(options, list) and len(options) <= 10:
        options = {chr(65 + i): value for i, value in enumerate(options)}
    if not isinstance(options, dict) or len(options) > 10:
        raise ValueError("Options must contain at most 10 named choices")
    # Nested choices and spreadsheet columns can refer to the same answer key.
    # Reject conflicting text before it silently changes what the answer means.
    normalized: dict[str, str] = {}

    def add_option(label: str, value: object) -> None:
        text = _cell(value)
        if not text:
            return
        if label in normalized and normalized[label] != text:
            raise ValueError(f"Conflicting values for option {label}")
        normalized[label] = text

    for key, value in options.items():
        add_option(str(key).strip().upper(), value)
    # Use the original columns so "A" and " a " cannot overwrite one another.
    columns: dict[str, list[object]] = {}
    for key, value in raw.items():
        match = re.fullmatch(r"(?:选项)?([A-J])", str(key).strip().upper())
        if match:
            columns.setdefault(match[1], []).append(value)
    for letter in sorted(columns):
        for value in columns[letter]:
            add_option(letter, value)
    options = normalized
    if len(options) > 10 or any(not key or len(key) > 100 for key in options):
        raise ValueError("Options must contain at most 10 named choices")
    # The quiz renderer accepts legacy hyphenated and space-separated names.
    raw_type = re.sub(r"[-\s]+", "_", _cell(fields["question_type"]).lower())
    if raw_type == "choice" or (
        raw_type == "concept" and options and not options.keys() <= {"T", "F"}
    ):
        raw_type = (
            "multi_choice"
            if answer
            and answer.upper() not in options
            and answer not in options.values()
            and re.fullmatch(r"[A-Ja-j](?:[,;，；\s]*[A-Ja-j])+", answer)
            else "single_choice"
        )
    kind = TYPES.get(raw_type) if raw_type else ("single_choice" if options else "short_answer")
    if kind is None:
        raise ValueError("Unknown question type")
    if kind == "true_false":
        truths = {"true", "正确", "对", "是", "t", "yes", "1"}
        falses = {"false", "错误", "错", "否", "f", "no", "0"}
        if answer and answer.lower() not in truths | falses:
            raise ValueError("A true/false answer must be true or false")
        options = {"T": "True", "F": "False"}
        if answer:
            answer = "T" if answer.lower() in truths else "F"
    if kind in {"single_choice", "multi_choice"}:
        if len(options) < 2:
            raise ValueError("Choice questions need at least two options")
        labels = set()
        if (
            (prefer_multi_labels or re.fullmatch(r"[A-Za-z]+", answer))
            and raw_type in {"multi_choice", "multiple_select"}
            and answer.upper() not in options
        ):
            from .bank_answers import multi_select_labels

            labels = multi_select_labels(answer, {key: key for key in options})
        if labels:
            answer = ",".join(sorted(labels))
        elif answer.upper() not in options:
            # Generated entries may store the literal option or a labelled
            # answer. Never discard conflicting text just because a key exists.
            matches = [key for key, text in options.items() if text == answer] or [
                key for key, text in options.items() if text.casefold() == answer.casefold()
            ]
            labelled = re.fullmatch(r"(?:\(([a-z])\)|([a-z])[).:\-])\s*(.*)", answer, re.I | re.S)
            if labelled:
                key = (labelled[1] or labelled[2]).upper()
                text = labelled[3].strip()
                if key in options and (not text or text.casefold() == options[key].casefold()):
                    matches = list(dict.fromkeys([*matches, key]))
            if len(matches) == 1:
                answer = matches[0]
        keys = [key.strip().upper() for key in re.split(r"[,;，、；\s]+", answer) if key.strip()]
        if kind == "multi_choice" and len(keys) == 1 and keys[0] not in options:
            keys = list(keys[0])
        if answer and (
            not keys
            or any(key not in options for key in keys)
            or (kind == "single_choice" and len(keys) != 1)
        ):
            raise ValueError("The answer must name existing option keys (multi-choice: A,C)")
        answer = ",".join(sorted(set(keys)))
    tags_value = fields["tags"]
    if isinstance(tags_value, str) and tags_value.startswith('["') and tags_value.endswith('"]'):
        tags_value = json.loads(tags_value)
    tags = tags_value if isinstance(tags_value, list) else re.split(r"[,;，；]", _cell(tags_value))
    tags = list(dict.fromkeys(_cell(tag) for tag in tags if _cell(tag)))
    if len(tags) > 20 or any(len(tag) > 100 for tag in tags):
        raise ValueError("Use at most 20 tags, each up to 100 characters")
    result = dict(
        question=question,
        question_type=kind,
        options=options,
        correct_answer=answer,
        explanation=_cell(fields["explanation"]),
        difficulty=_cell(fields["difficulty"]),
        user_answer=_cell(fields["user_answer"]),
        tags=tags,
    )
    result["question_id"] = "import:" + question_identity(result)
    return result


def question_identity(question: dict) -> str:
    """Exact identity shared by import and duplicate review, without changing stored text."""
    identity = {
        key: question[key] for key in ("question", "question_type", "options", "correct_answer")
    }
    if question["question_type"] in {"multi_choice", "multiple_select"}:
        from .bank_answers import multi_select_labels

        options = question["options"]
        answer = question["correct_answer"]
        if isinstance(options, dict) and answer.upper().strip() not in options:
            labels = multi_select_labels(answer, {key: key for key in options})
            if labels:
                identity["correct_answer"] = ",".join(sorted(labels))
    return hashlib.sha256(
        json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def _practice_result(row: dict) -> dict:
    """Validate the exported snapshot only when the learner explicitly opts in."""

    def flag(key: str) -> bool:
        value = _cell(row.get(key)).lower()
        if value not in {"true", "false", "1", "0"}:
            raise ValueError(f"Missing or invalid {key} in exported results")
        return value in {"true", "1"}

    correct = flag("is_correct")
    result = _cell(row.get("result")) or ("correct" if correct else "incorrect")
    if result not in ASSESSMENT_RESULTS or correct != (result == "correct"):
        raise ValueError("The exported result and is_correct fields disagree")
    try:
        created = float(_cell(row.get("created_at")))
    except ValueError as exc:
        raise ValueError("Expected a creation time in Unix seconds") from exc
    if not math.isfinite(created) or not 0 < created < 253402300800:
        raise ValueError("Invalid creation time in exported results")
    return {
        "result": result,
        "is_correct": correct,
        "resolved": flag("resolved"),
        "created_at": created,
    }


def preview(
    data: bytes, filename: str, *, skip_invalid: bool = False, restore_results: bool = False
) -> dict:
    questions, errors = [], []
    exam = Path(filename).suffix.lower() in EXAM_EXTENSIONS
    for number, row in parse_rows(data, filename, skip_invalid=skip_invalid):
        try:
            if isinstance(row, ValueError):
                raise row
            pending = str(row.get("answer_pending", "")).lower() == "true"
            question = normalize_question(row, allow_missing_answer=exam or pending)
            if restore_results:
                question["practice_result"] = _practice_result(row)
            questions.append(question)
        except (ValueError, TypeError) as exc:
            errors.append({"row": number, "message": str(exc)})
    if not questions and not errors:
        raise ValueError("The file contains no questions")
    return {"questions": questions, "errors": errors, "exam": exam}
