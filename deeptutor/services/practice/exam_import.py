"""Read numbered exam questions locally, without generating missing answers."""

from __future__ import annotations

from contextlib import ExitStack
import io
from itertools import islice
from pathlib import Path
import re
import zipfile
import zlib

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from deeptutor.utils import isolated_worker
from deeptutor.utils.document_images import (
    docx_blocks,
    docx_paragraphs,
    docx_table_rows,
    render_docx_text,
)
from deeptutor.utils.file_types import FileTypeRouter

EXAM_EXTENSIONS = frozenset({".pdf", ".docx", ".md", ".markdown"})
_MAX_CHARS = 1_000_000
_MAX_PAGES = 500
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# Stands in for an embedded picture: the exam importer cannot read or store
# picture bytes, but the text must say a picture was there rather than drop it.
_PICTURE = "[Picture]"


def _extract_pdf(data: bytes, max_pages: int) -> str:
    """Worker entry point. Keep native parsing off the API threads."""
    with ExitStack() as stack:
        # Prefer the same engine as reading mode. Some CJK fonts don't have
        # a ToUnicode map and pypdf may return binary strings for these pages.
        try:
            import pymupdf
        except ImportError:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            encrypted = reader.is_encrypted
            source = reader.pages
            texts = (page.extract_text() for page in source)
        else:
            document = stack.enter_context(pymupdf.open(stream=data, filetype="pdf"))
            encrypted = document.is_encrypted
            source = document
            texts = (page.get_text() for page in document)
        if encrypted:
            raise ValueError("Unlock the PDF before importing")
        if len(source) > max_pages:
            raise ValueError(f"Import at most {max_pages} PDF pages at a time")
        pages = []
        size = 0
        for text in texts:
            text = text or ""
            size += len(text)
            if size > _MAX_CHARS:
                raise ValueError("The exam contains too much text. Split it into smaller files.")
            pages.append(text)
    if not any(page.strip() for page in pages):
        raise ValueError("No text found in the PDF. Run OCR on scanned pages before importing.")
    return "\n".join(pages)


def _pdf_text(data: bytes) -> str:
    if not data.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF header")
    try:
        return isolated_worker.run_in_isolated_process_sync(
            "deeptutor.services.practice.exam_import:_extract_pdf", data, _MAX_PAGES
        )
    except isolated_worker.IsolatedWorkerTimeout as exc:
        raise ValueError("PDF processing timed out. Split the file and try again.") from exc
    except isolated_worker.IsolatedWorkerError as exc:
        if exc.remote_type == "ValueError":
            raise ValueError(str(exc)) from exc
        if exc.remote_type == "ModuleNotFoundError":
            raise ValueError("Install the document parsing module to import PDFs") from exc
        raise ValueError("Could not read the PDF. Check the file and try again.") from exc


def _numbered_lists(archive: zipfile.ZipFile) -> set[str]:
    """Resolve Word's top-level decimal lists without mistaking bullets for questions."""
    if "word/numbering.xml" not in archive.namelist():
        return set()
    root = ElementTree.fromstring(archive.read("word/numbering.xml"), forbid_dtd=True)
    decimal = set()
    for definition in root.findall("{*}abstractNum"):
        fmt = definition.find(f"./{{*}}lvl[@{_W}ilvl='0']/{{*}}numFmt")
        if fmt is not None and fmt.get(_W + "val") == "decimal":
            decimal.add(definition.get(_W + "abstractNumId"))
    numbered = set()
    for item in root.findall("{*}num"):
        reference = item.find("{*}abstractNumId")
        if reference is not None and reference.get(_W + "val") in decimal:
            numbered.add(item.get(_W + "numId", ""))
    return numbered


def _table_rows_text(rows: list[list[str]]) -> list[str]:
    """Render table rows as tab-separated lines, keeping empty cells.

    A tab keeps every value under its own column, so an empty cell leaves a
    visible gap (``乙\\t\\t七``) instead of pulling the next value left. Spaces
    are stripped from the cell edges only; inner newlines become spaces so a
    row stays one line. An empty cell at the end of a row leaves a trailing
    tab here; the exam reader strips trailing whitespace from each line, so
    only interior gaps are guaranteed to survive into the question text.
    """
    lines = []
    for row in rows:
        if not any(cell.strip() for cell in row):
            continue
        lines.append("\t".join(" ".join(cell.splitlines()).strip() for cell in row))
    return lines


def _table_is_layout(rows: list[list[str]]) -> bool:
    """Whether a table lays out separate content side by side, not data.

    Papers sometimes put two question columns in a borderless table, or a
    stem in one cell and its answer in the next. Such a table is read as its
    plain paragraph list, one line per cell paragraph, so each numbering
    marker keeps its own line. A data table (cells holding short values, a
    row of a grid) keeps tab-separated rows.
    """
    for row in rows:
        for cell in row:
            first = next((line.strip() for line in cell.splitlines() if line.strip()), "")
            if first and (_QUESTION.match(first) or _LABEL.match(first)):
                return True
    return False


def _render_paragraph(paragraph, numbered: set[str], number: int) -> tuple[int, str]:
    """Render one paragraph line, numbering Word's automatic decimal lists."""
    text = render_docx_text(paragraph, nested_paragraphs=False, image_placeholder=_PICTURE).strip()
    if not text:
        return number, ""
    # Word stores automatic list numbers outside the visible text.
    style = paragraph.find("./{*}pPr/{*}pStyle")
    list_id = paragraph.find("./{*}pPr/{*}numPr/{*}numId")
    level = paragraph.find("./{*}pPr/{*}numPr/{*}ilvl")
    if (style is not None and style.get(_W + "val") == "ListNumber") or (
        list_id is not None
        and list_id.get(_W + "val") in numbered
        and (level is None or level.get(_W + "val") == "0")
    ):
        number += 1
        if not _QUESTION.match(text):
            text = f"{number}. {text}"
    return number, text


def _docx_text(data: bytes) -> str:
    # Read just the main document, including tables and equations. Do not load
    # linked resources, headers or comments into the question bank.
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) > 2000 or sum(m.file_size for m in members) > 30 * 1024 * 1024:
                raise ValueError("The expanded Word document exceeds 30 MB or 2,000 parts")
            numbered = _numbered_lists(archive)
            xml = archive.read("word/document.xml")
        root = ElementTree.fromstring(xml, forbid_dtd=True)
        lines = []
        number = 0
        for kind, block in docx_blocks(root):
            if kind == "tbl":
                rows = docx_table_rows(block, image_placeholder=_PICTURE)
                if not _table_is_layout(rows):
                    lines.extend(_table_rows_text(rows))
                    continue
                # A layout table: read every cell paragraph as its own line,
                # in the order the paragraphs appear in the document.
                for paragraph in docx_paragraphs(block):
                    number, text = _render_paragraph(paragraph, numbered, number)
                    if text:
                        lines.append(text)
                continue
            number, text = _render_paragraph(block, numbered, number)
            if text:
                lines.append(text)
        return "\n".join(lines)
    except (
        zipfile.BadZipFile,
        KeyError,
        ElementTree.ParseError,
        DefusedXmlException,
        zlib.error,
        OSError,
        RuntimeError,
    ) as exc:
        raise ValueError("Could not read the Word document. Upload a valid .docx file.") from exc


# Keep decimal numbers (e.g. 3.14) inside the stem. Markdown headings, bullets
# and bold labels are common in question sheets exported from editors.
_PREFIX = r"^(?:#{1,6}\s+|[-*+]\s+)?(?:\*\*)?"
_QUESTION = re.compile(
    _PREFIX + r"(?:(?:第\s*(\d{1,4})\s*题|(?:Q(?:uestion)?|问题|题目)\s*(\d{1,4}))[.．:：、)）]?"
    r"|[（(](\d{1,4})[）)]|(\d{1,4})(?:[.．](?!\d)|[、:：)）]))(?:\*\*)?\s*",
    re.I,
)
_KEY_HEADING = re.compile(
    _PREFIX + r"[【\[]?(?:参考答案|答案(?:与解析|及解析|汇总)?|Answer\s*Key|Answers)[】\]]?"
    r"(?:\*\*)?[:：]?(?:\*\*)?\s*",
    re.I,
)
_SECTION = re.compile(
    _PREFIX + r"(?:[一二三四五六七八九十]+[.．、]\s*|(?:Part|Section)\s+\w+[.：:]?\s+)?"
    r"(单选题|多选题|(?:[单多]项)?选择题|判断题|填空题|简答题|计算题|解答题|"
    r"multiple choice|multiple select|true\s*(?:or|/)\s*false|short answer|fill in the blanks)"
    r"(?:\*\*)?(?:\s*[(（:：].*)?$",
    re.I,
)
_KEY_NUMBER = re.compile(
    r"(?:(?<!\S)|(?<=[,，;；]))(?:Q\s*)?(\d{1,4})(?:[.．](?!\d)|[:：、)）])\s*(?=\S)", re.I
)
_OPTION = re.compile(
    r"(?:(?<!\S)|(?<=[?？：；]))(?:[-*+]\s+)?(?:\*\*)?"
    r"(?:[（(]([A-J])[）)]|([A-J])[.．、:：)）])(?:\*\*)?\s*"
)
_LABEL = re.compile(
    r"(?:(?<!\S)|(?=【)|(?<=[A-J。；]))(?:[-*+]\s+)?(?P<bold>\*\*)?[【\[]?"
    r"(?:(?P<answer>(?:参考|正确)?答案|Correct Answer|Answer|Ans)|解析|解答|Explanation|Solution)"
    r"(?:\*\*[:：]|[】\]:：](?(bold)(?:\*\*)?))[:：]?\s*",
    re.I,
)


# Kinds of question number, outermost first: 第1题 / Q1, 1. / 1、, 1), (1).
_TITLE, _DOT, _CLOSE, _PAREN = range(4)


def _marker(line: str) -> tuple[int, int, str] | None:
    """Return the number, its kind and the rest of a line that starts with one."""
    match = _QUESTION.match(line)
    if not match:
        return None
    number = int(next(group for group in match.groups() if group))
    if match[1] or match[2]:
        kind = _TITLE
    elif match[3]:
        kind = _PAREN
    else:
        kind = _CLOSE if re.search(r"\d[)）]", match[0]) else _DOT
    stem = line[match.end() :]
    if match[0].count("**") == 1 and stem.endswith("**"):
        stem = stem[:-2]
    return number, kind, stem


class _Splitter:
    """Tell a new question from a sub-question or a numbered solution step."""

    def __init__(self, lines: list[str]):
        self.lines = lines
        self.markers = [_marker(line.lstrip()) for line in lines]
        self.new_section()

    def new_section(self) -> None:
        self.main: tuple[int, int] | None = None  # number and kind of the current question
        self.nested: tuple[int, int] | None = None  # the same for its latest sub-item
        self.answered = False
        self.explaining = False

    def read(self, text: str) -> None:
        for label in _LABEL.finditer(text):
            self.answered = True
            self.explaining = not label["answer"]

    def starts_question(self, index: int) -> bool:
        number, kind, _ = self.markers[index]  # type: ignore[misc]
        if self.main is not None and self._is_nested(index, number, kind):
            self.nested = (number, kind)
            return False
        self.new_section()
        self.main = (number, kind)
        return True

    def _is_nested(self, index: int, number: int, kind: int) -> bool:
        assert self.main is not None
        main_number, main_kind = self.main
        inner = kind > main_kind
        if not inner and not self.explaining:
            return False
        if number == 1:
            # An item with its own options or answer is a question in its own
            # right, unless it is the only one: then the answer is for the whole.
            if not self._stands_alone(index):
                return True
            following = next(
                (marker for marker in islice(self.markers, index + 1, None) if marker), None
            )
            return inner and not self.answered and (following or ())[:2] != (2, kind)
        if self.nested != (number - 1, kind):
            return False
        if inner or number != main_number + 1:
            return True
        # "2." follows both step 1 and question 1. It is a step if the real
        # question 2 is still to come, or if it is never answered itself.
        labelled = False
        body = []
        for i in range(index, len(self.lines)):
            line = self.lines[i].lstrip()
            if i > index and (_SECTION.match(line) or _KEY_HEADING.fullmatch(line)):
                break
            later = self.markers[i]
            if i > index and later and later[1] <= main_kind:
                if later[0] == number:
                    return True
                if later[0] == 1 or labelled:
                    break
            labelled = labelled or bool(_LABEL.search(line))
            body.append(line)
        return not labelled and not self._has_answer_or_options("\n".join(body))

    def _stands_alone(self, index: int) -> bool:
        text = [self.markers[index][2]]  # type: ignore[index]
        for i in range(index + 1, len(self.lines)):
            if self.markers[i] or _SECTION.match(self.lines[i].lstrip()):
                break
            text.append(self.lines[i])
        return self._has_answer_or_options("\n".join(text))

    @staticmethod
    def _has_answer_or_options(text: str) -> bool:
        return bool(_LABEL.search(text)) or len(_OPTION.findall(text)) > 1


def _answer_key(lines: list[str], restarts: bool) -> list[dict[int, str]]:
    """Map the printed question numbers, even if a paper skips a number.

    A paper whose sections each start from 1 has a key that does the same, so it
    is returned as one map per section.
    """
    parts: list[dict[int, list[str]]] = [{}]
    number = None
    for raw in lines:
        line = raw.strip()
        title = _SECTION.match(line)
        if title:
            number = None
            if restarts and parts[-1]:
                parts.append({})
            # "一、选择题：1. A 2. B" keeps its answers on the heading line.
            line = line[title.end(1) :]
            first = re.search(r"(?<=[:：)）\s])\d{1,4}(?:[.．](?!\d)|[、:：)）])", line)
            if first is None:
                continue
            line = line[first.start() :]
        pieces = _KEY_NUMBER.split(line)
        if number is not None and pieces[0]:
            parts[-1][number].append(pieces[0])
        for key, text in zip(pieces[1::2], pieces[2::2], strict=True):
            number = int(key)
            if parts[-1] and restarts and number == 1:
                parts.append({})
            if number in parts[-1]:
                raise ValueError("Repeated question number in the answer key")
            parts[-1][number] = [text.strip().rstrip(",，;；")]
    return [{number: "\n".join(texts).strip() for number, texts in part.items()} for part in parts]


def _question(lines: list[str], key: str, section: str) -> dict:
    text = "\n".join(lines)
    if key:
        text += f"\nAnswer: {key}"
    # Split off the solution first: an explanation may itself mention "A." or "B.".
    labels = list(_LABEL.finditer(text))
    body = text[: labels[0].start()].strip() if labels else text.strip()
    answer = ""
    explanations = []
    for i, label in enumerate(labels):
        end = labels[i + 1].start() if i + 1 < len(labels) else len(text)
        value = text[label.end() : end].strip()
        if label["answer"]:
            if value.startswith("**") and value.endswith("**"):
                value = value[2:-2].strip()
            if answer and answer != value:
                raise ValueError("Conflicting answers for this question")
            answer = value
        else:
            explanations.append(value)

    options = {}
    markers = list(_OPTION.finditer(body))
    # A sentence ending in "vitamin A." is not a set of options.
    if len(markers) > 1 or (markers and body[: markers[0].start()].endswith("\n")):
        for i, marker in enumerate(markers):
            letter = marker[1] or marker[2]
            if letter in options:
                raise ValueError(f"Repeated option {letter}")
            end = markers[i + 1].start() if i + 1 < len(markers) else len(body)
            options[letter] = body[marker.end() : end].strip()
        body = body[: markers[0].start()].strip()

    if options:
        keyed = re.fullmatch(r"([a-jA-J])[.。．、)）]\s*(.*)", answer)
        if keyed and (not keyed[2] or keyed[2] == options.get(keyed[1].upper())):
            answer = keyed[1]
        letters = re.sub(r"[,，;；、\s]", "", answer).upper()
        multiple = (
            len(letters) > 1 and set(letters) <= options.keys() and answer not in options.values()
        )
        select_all = re.search(
            r"多项?选|select all|choose all|multiple select", section + body, re.I
        )
        kind = "multi_choice" if multiple or select_all else "single_choice"
        if multiple:
            answer = answer.replace("、", ",")
    elif (
        answer.lower() in {"true", "false", "正确", "错误", "对", "错", "√", "×"}
        or "判断题" in section + body
        or section.startswith("true")
    ):
        kind = "true_false"
        answer = {"√": "T", "×": "F"}.get(answer, answer)
    else:
        blank = "___" in body or "填空题" in section + body or section == "fill in the blanks"
        kind = "fill_blank" if blank else "short_answer"
    return {
        "question": body,
        "question_type": kind,
        "options": options,
        "correct_answer": answer,
        "explanation": "\n".join(explanations),
    }


def parse_exam(data: bytes, filename: str) -> list[tuple[int, dict | ValueError]]:
    """Return one raw import row or row error per question, in document order."""
    from .importing import MAX_BYTES, MAX_ROWS

    if not data or len(data) > MAX_BYTES:
        raise ValueError("Choose a non-empty file up to 5 MB")
    suffix = Path(filename).suffix.lower()
    if suffix not in EXAM_EXTENSIONS:
        raise ValueError("Choose a PDF, Word (.docx) or Markdown exam")
    if suffix == ".pdf":
        text = _pdf_text(data)
    elif suffix == ".docx":
        text = _docx_text(data)
    else:
        text = FileTypeRouter.decode_bytes(data)
    if len(text) > _MAX_CHARS:
        raise ValueError("The exam contains too much text. Split it into smaller files.")
    if "\x00" in text:
        raise ValueError("Invalid exam text")

    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    splitter = _Splitter(lines)
    # Lines and section title of each question.
    blocks: list[tuple[list[str], str]] = []
    # Printed number -> position in ``blocks``, once per run of numbering.
    runs: list[dict[int, int]] = [{}]
    key_lines: list[str] | None = None
    section = ""
    previous = 0
    for i, raw in enumerate(lines):
        line = raw.lstrip()
        if re.fullmatch(r"[-*_]{3,}", line):
            continue
        title = _SECTION.match(line)
        if title:
            section = title[1].lower()
            splitter.new_section()
            continue
        heading = _KEY_HEADING.match(line)
        if blocks and heading:
            start = line[heading.end() :]
            following = lines[i + 1].strip() if i + 1 < len(lines) else ""
            # "答案：" may introduce the answer to this question on the next line.
            if _KEY_NUMBER.match(start) or (
                not start and (_KEY_NUMBER.match(following) or _SECTION.match(following))
            ):
                key_lines = [start, *lines[i + 1 :]]
                break
            if not start and not _LABEL.match(line):
                raise ValueError("Number the answers in the answer key to match the questions")
        marker = splitter.markers[i]
        if marker and splitter.starts_question(i):
            if len(blocks) >= MAX_ROWS:
                raise ValueError(f"Import at most {MAX_ROWS} questions at a time")
            number, _, stem = marker
            if number <= previous:
                runs.append({})
            previous = number
            runs[-1][number] = len(blocks)
            blocks.append(([stem], section))
            splitter.read(stem)
        elif blocks:
            blocks[-1][0].append(raw)
            splitter.read(line)
    if not blocks:
        raise ValueError("No numbered questions found. Start each question with 1., 2., etc.")
    answers: dict[int, str] = {}
    if key_lines is not None:
        numbers = [number for run in runs for number in run]
        restarts = len(numbers) != len(set(numbers))
        if not restarts:
            runs = [{number: index for run in runs for number, index in run.items()}]
        keys = _answer_key(key_lines, restarts)
        if len(keys) != len(runs) or any(
            not key.keys() <= run.keys() for key, run in zip(keys, runs)
        ):
            raise ValueError("The answer key does not match the question numbers")
        for key, run in zip(keys, runs, strict=True):
            answers.update({run[number]: text for number, text in key.items()})
    rows: list[tuple[int, dict | ValueError]] = []
    for index, (parts, section) in enumerate(blocks):
        try:
            rows.append((index + 1, _question(parts, answers.get(index, ""), section)))
        except ValueError as exc:
            rows.append((index + 1, exc))
    return rows
