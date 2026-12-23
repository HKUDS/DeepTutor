"""Read numbered exam questions locally, without generating missing answers."""

from __future__ import annotations

from contextlib import ExitStack
import io
from pathlib import Path
import re
import zipfile
import zlib

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from deeptutor.utils.document_images import docx_paragraphs, render_docx_text
from deeptutor.utils.file_types import FileTypeRouter

EXAM_EXTENSIONS = frozenset({".pdf", ".docx", ".md", ".markdown"})
_MAX_CHARS = 1_000_000
_MAX_PAGES = 500
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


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
    from deeptutor.runtime.isolated_worker import (
        IsolatedWorkerError,
        IsolatedWorkerTimeout,
        run_in_isolated_process_sync,
    )

    if not data.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF header")
    try:
        return run_in_isolated_process_sync(
            "deeptutor.services.practice.exam_import:_extract_pdf", data, _MAX_PAGES
        )
    except IsolatedWorkerTimeout as exc:
        raise ValueError("PDF processing timed out. Split the file and try again.") from exc
    except IsolatedWorkerError as exc:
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
        for paragraph in docx_paragraphs(root):
            text = render_docx_text(paragraph, nested_paragraphs=False).strip()
            if not text:
                continue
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


def _answer_key(lines: list[str]) -> dict[int, str]:
    """Map the printed question numbers, even if a paper skips a number."""
    answers: dict[int, list[str]] = {}
    number = None
    for line in lines:
        parts = _KEY_NUMBER.split(line.strip())
        if number is not None and parts[0]:
            answers[number].append(parts[0])
        for key, text in zip(parts[1::2], parts[2::2], strict=True):
            number = int(key)
            if number in answers:
                raise ValueError("Repeated question number in the answer key")
            answers[number] = [text.strip().rstrip(",，;；")]
    return {number: "\n".join(parts).strip() for number, parts in answers.items()}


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
    blocks: list[tuple[int, list[str], str]] = []
    answers: dict[int, str] = {}
    section = ""
    for i, raw in enumerate(lines):
        line = raw.lstrip()
        if re.fullmatch(r"[-*_]{3,}", line):
            continue
        title = _SECTION.match(line)
        if title:
            section = title[1].lower()
            continue
        heading = _KEY_HEADING.match(line)
        if blocks and heading:
            start = line[heading.end() :]
            # "答案：" may introduce the answer to this question on the next line.
            if _KEY_NUMBER.match(start) or (
                not start and i + 1 < len(lines) and _KEY_NUMBER.match(lines[i + 1].strip())
            ):
                answers = _answer_key([start, *lines[i + 1 :]])
                break
            if not start and not _LABEL.match(line):
                raise ValueError("Number the answers in the answer key to match the questions")
        match = _QUESTION.match(line)
        if match:
            if len(blocks) >= MAX_ROWS:
                raise ValueError(f"Import at most {MAX_ROWS} questions at a time")
            number = int(next(group for group in match.groups() if group))
            stem = line[match.end() :]
            if match[0].count("**") == 1 and stem.endswith("**"):
                stem = stem[:-2]
            blocks.append((number, [stem], section))
        elif blocks:
            blocks[-1][1].append(raw)
    if not blocks:
        raise ValueError("No numbered questions found. Start each question with 1., 2., etc.")
    numbers = [number for number, _, _ in blocks]
    if answers and (not answers.keys() <= set(numbers) or len(numbers) != len(set(numbers))):
        raise ValueError("The answer key does not match the question numbers")
    rows: list[tuple[int, dict | ValueError]] = []
    for index, (number, parts, section) in enumerate(blocks, 1):
        try:
            rows.append((index, _question(parts, answers.get(number, ""), section)))
        except ValueError as exc:
            rows.append((index, exc))
    return rows
