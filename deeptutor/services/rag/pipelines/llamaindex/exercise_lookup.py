"""Read-only, structural exercise lookup ahead of semantic retrieval.

Only completed parses of PDFs actually present in the selected KB are read.
No OCR, model call, index write, or global cross-KB search is performed here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from typing import Any
import unicodedata

from deeptutor.services.parsing.cache import source_hash_from_path
from deeptutor.services.rag.source_pages import PDF_GLOB, _list_item_pieces

MAX_QUESTIONS = 30
MAX_CONTENT = 24000
_SKIP = {"header", "footer", "page_header", "page_footer", "page_number"}
_PAIR = re.compile(r"(?<![\dA-Za-z.])(\d{1,3})\s*[-.]\s*(\d{1,3})(?!\d|[.-]\d)")
_CHAPTER = re.compile(r"第\s*([零〇一二两三四五六七八九十百\d]+)\s*章")
_START = re.compile(r"^\s*(?:(\d{1,3})\s*[-.]\s*(\d{1,3})[.、]?\s*|(\d{1,3})[.、]\s+)(?=\S)")
_PAGE = re.compile(r"[(（]?(?:\d+(?:\s*[-–—]\s*\d+)?|[ivxlc]+)\s*页?[)）]?", re.I)
_BETWEEN_TERMS = tuple("+-−*/×·=<>≤≥,，、;；")
_INTENT = re.compile(
    r"习题|思考题|练习题|题干|题目|第.{0,8}题|解答|怎么做|怎么解|problem|exercise", re.I
)

# A dot also writes a decimal: "2.5 kg", "2.5x + 1" and "x = 2.5" are not exercises.
_QUANTITY = re.compile(
    r"\s*[%°]|[i-z]\s*[+*/=^-]\s*\w"
    r"|\s*(?:[kmnμ]?mol|[kM]?eV|[kM]?Pa|k[gmJWNV]|[cmnμ]m|m[gLlsVA]|[kM]?Hz|m/s"
    r"|hours?|min(?:ute)?s?|seconds?|days?|years?|times|percent|degrees?"
    r"|met(?:er|re)s?|lit(?:er|re)s?|miles?|grams?)(?![A-Za-z])"
    r"|\s*(?:千克|公斤|厘米|毫米|千米|公里|分钟|小时)"
)
# Right after "Exercise 3.5" these can also belong to the text that follows it.
_AMBIGUOUS = re.compile(
    r"\s*[+×÷=^<>]|\*\w|\s+\*|\s*/(?!\s*\d{1,3}\.\d)"
    r"|\s*(?:[gmslLNJWVK](?![A-Za-z.])|[米克秒升伏牛焦瓦倍元]|度(?!量))"
)
_NAMED = re.compile(
    r"(?:习题|练习题|思考题|(?:exercise|problem|question)s?)\s*(?:no\.?|number)?\s*[#(]?\s*$", re.I
)
_OTHER = re.compile(
    r"(?:[=≈<>*×÷^]|\b(?:equals|times|version|section|figure|equation|table|example)|等于)$",
    re.I,
)
# "is" also names an exercise ("the one I need is 3.5"), so it marks a value only
# after a quantity or a one-letter variable.
_VALUE_IS = re.compile(
    r"(?:\b(?:the|a|an|its|my|your|their)\s+(?:(?:initial|final|total|average|correct)\s+)?"
    r"(?:answer|result|value|mass|weight|speed|velocity|acceleration|length|width|height"
    r"|distance|radius|diameter|area|volume|density|temperature|pressure|force|energy"
    r"|ratio|probability|average|angle|slope|coefficient|constant|concentration|frequency)"
    r"|(?<![\w'])(?:pH|pi|π|[b-hj-z]))\s+(?:is|was)$",
    re.I,
)
_VALUE_SHI = re.compile(
    r"(?:答案|结果|的值|数值|质量|速度|长度|高度|距离|半径|直径|面积|体积|密度|温度|压强|概率|圆周率"
    r"|(?<![A-Za-z])(?:pH|π|[b-hj-z]))\s*[是为]$",
    re.I,
)


def _is_measurement(query: str, match: re.Match[str]) -> bool:
    """Whether a dotted pair is a decimal number rather than an exercise."""
    if "." not in match[0]:
        return False
    before = query[max(0, match.start() - 30) : match.start()]
    after = query[match.end() : match.end() + 12]
    if _QUANTITY.match(after):
        return True
    if _NAMED.search(before):
        return False
    if _AMBIGUOUS.match(after):
        return True
    stem = before.rstrip()
    if _OTHER.search(stem):
        return True
    # The suffix test keeps the longer pattern off most of a long list of numbers.
    if stem.endswith(("是", "为")):
        return bool(_VALUE_SHI.search(stem))
    return stem.lower().endswith(("is", "was")) and bool(_VALUE_IS.search(stem))


def _normal(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(str.maketrans("—–−－", "----"))


def _number(text: str) -> int:
    if text.isdecimal():
        return int(text)
    digits = dict(zip("零〇一二两三四五六七八九", [0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9]))
    value = current = 0
    for char in text:
        if char in digits:
            current = digits[char]
        elif char in "十百":
            value += (current or 1) * (10 if char == "十" else 100)
            current = 0
    return value + current


def requested_exercises(query: str) -> tuple[list[tuple[int, int]], str | None]:
    """Do not interpret formula/figure/section queries or arithmetic as exercises."""
    query = _normal(query)
    explicit = bool(_INTENT.search(query))
    if not explicit and re.search(
        r"公式|方程|图\s*\d|式\s*\d|节|section|equation|figure", query, re.I
    ):
        return [], None
    matches = list(_PAIR.finditer(query))
    bare = re.sub(r"[\d\s.,、;:()\-]+", "", query) == ""
    lookup_request = bool(re.search(r"找|查找|查一下|查下|搜索|lookup|find", query, re.I))
    if not explicit and not bare and not lookup_request:
        return [], None
    if not bare:
        matches = [match for match in matches if not _is_measurement(query, match)]
    keys = []
    for match in matches:
        key = (int(match[1]), int(match[2]))
        if all(key) and key not in keys:
            keys.append(key)
    chapter = _CHAPTER.search(query)
    if not keys and chapter:
        for match in re.finditer(r"第?\s*(\d{1,3})\s*题", query[chapter.end() :]):
            key = (_number(chapter[1]), int(match[1]))
            if all(key) and key not in keys:
                keys.append(key)
    # Bounded explicit ranges, e.g. 2-13 至 2-15.
    for left, right in zip(matches, matches[1:]):
        if re.fullmatch(r"\s*(?:到|至|~|～)\s*", query[left.end() : right.start()]):
            a, b = (int(left[1]), int(left[2])), (int(right[1]), int(right[2]))
            if a in keys and a[0] == b[0] and a[1] < b[1]:
                # Both endpoints are already present. At most MAX_QUESTIONS - 1
                # interior keys suffice to trigger the batch notice.
                end = min(b[1], a[1] + MAX_QUESTIONS)
                pos = keys.index(a)
                keys[pos : pos + 1] = [(a[0], n) for n in range(a[1], end)]
                if end < b[1]:
                    break
    kind = (
        "思考题"
        if "思考题" in query
        else "习题"
        if re.search(r"习题|练习题|exercise", query, re.I)
        else None
    )
    return list(dict.fromkeys(keys)), kind


def _is_contents_line(line: str) -> bool:
    """Whether dots lead from a title to a page number, as in "Integrals ... 45".

    "1 + 2 + ... + 10" and "1, 2, ... 10" are mathematics.
    """
    end = max(line.rfind("."), line.rfind("…")) + 1
    title = line[:end].rstrip(" \t.…")
    leader = line[len(title) : end]
    return (
        leader.count(".") + 3 * leader.count("…") >= 3
        and not title.endswith(_BETWEEN_TERMS)
        and _PAGE.fullmatch(line[end:].strip()) is not None
    )


def _text(block: dict[str, Any]) -> str:
    parts = []
    for key in (
        "text",
        "content",
        "body",
        "code_body",
        "table_body",
        "image_caption",
        "image_footnote",
        "table_caption",
        "table_footnote",
    ):
        value = block.get(key)
        if isinstance(value, list):
            value = "\n".join(str(v) for v in value)
        if isinstance(value, str) and value.strip() and value.strip() not in parts:
            parts.append(value.strip())
    items = "\n".join(p.strip() for p in _list_item_pieces(block.get("list_items")) if p.strip())
    return "\n\n".join([*parts, items] if items else parts)


def _page(block: dict[str, Any]) -> int | None:
    try:
        return (
            int(block["original_page"])
            if block.get("original_page") is not None
            else int(block["page_idx"]) + 1
        )
    except (KeyError, TypeError, ValueError):
        return None


@dataclass
class Exercise:
    """One numbered exercise and its contiguous parsed source blocks."""

    chapter: int
    number: int
    kind: str
    ordinal: int
    parts: list[str] = field(default_factory=list)
    pages: set[int] = field(default_factory=set)
    images: bool = False
    page_parts: dict[int, list[str]] = field(default_factory=dict)
    unlocated: bool = False


def collect_exercises(blocks: list[dict[str, Any]]) -> list[Exercise]:
    """Join problem text, equations and tables within exercise sections."""
    chapter = 0
    section_chapter = None
    qualified = False  # This section writes chapter and number, as in "3.5".
    step = 0  # Last number in the current exercise's own list.
    kind = None
    current = None
    exercises = []
    for ordinal, block in enumerate(blocks):
        if not isinstance(block, dict) or block.get("type") in _SKIP:
            continue
        if block.get("sub_type") == "ref_text":  # MinerU's bibliography lists.
            continue
        text = _text(block)
        normal = _normal(text)
        compact = re.sub(r"\s+", "", normal)
        # TOC lines are not chapter boundaries or exercise headings.
        ellipsis = "..." in text or "…" in text
        toc = ellipsis and any(map(_is_contents_line, text.splitlines()))
        heading = _CHAPTER.match(normal)
        chapter_title = heading and (
            block.get("text_level") or not re.search(r"[\d。,$，]", normal[heading.end() :])
        )
        if chapter_title and not ellipsis and len(text) < 100 and "\n" not in text:
            chapter = _number(heading[1])
            kind = None
            current = None
            continue
        if compact in {"习题", "练习题", "思考题", "Exercises", "Problems"}:
            kind = "思考题" if compact == "思考题" else "习题"
            current = None
            section_chapter = None
            qualified = False
            continue
        if not kind:
            continue
        caption = re.fullmatch(r"(?:习题|思考题)\s*(\d+)\s*[-.]\s*(\d+)", normal)
        if caption and block.get("type") != "image":
            # OCR occasionally drops the next question's opening paragraph.
            # A later question's figure caption still gives us a boundary;
            # never append its continuation to the preceding problem.
            if current and int(caption[1]) == current.chapter and int(caption[2]) > current.number:
                current = None
            continue
        # A new numbered section ends the exercise area even when OCR omitted
        # the intervening chapter title (common in image-based title pages).
        if block.get("text_level") and _START.match(normal):
            kind = None
            current = None
            continue
        if block.get("type") == "image":
            if current is not None:
                labels = [(int(m[1]), int(m[2])) for m in _PAIR.finditer(normal)]
                if labels and (current.chapter, current.number) not in labels:
                    if any(c == current.chapter and n > current.number for c, n in labels):
                        current = None
                    continue
                current.images = True
                if _page(block) is not None and _page(block) > 0:
                    current.pages.add(_page(block))
                else:
                    current.unlocated = True
            # Captions are image metadata, never the start of another exercise.
            continue
        listed = block.get("type") == "list"
        if toc and not listed:
            current = None
            kind = None
            continue
        if not text or re.fullmatch(r"\d+", text):
            continue
        # Some parsers put consecutive numbered problems in one text block or list.
        if listed:
            pieces = [p.strip() for p in _list_item_pieces(block.get("list_items")) if p.strip()]
        elif block.get("type") == "text":
            pieces = re.split(r"\n(?=\s*\d{1,3}(?:[-.]\d{1,3}[.、]?\s*|[.、]\s+)\S)", text)
        else:
            pieces = [text]
        for piece in pieces:
            match = _START.match(_normal(piece)) if listed or block.get("type") == "text" else None
            if listed and match and not (match[1] and (qualified or current is None)):
                # An exercise can hold a list of its own: items that are not
                # written like this section's numbers, or steps that count up
                # from 1, also across a page break. A list "1. 2." ahead of the
                # first exercise may only be instructions.
                number = int(match[2] or match[3])
                if match[1] or qualified or number == step + 1:
                    step = number
                    match = None
            if match:
                c = int(match[1]) if match[1] else chapter
                n = int(match[2] or match[3])
                # A different chapter here is usually a decimal measurement.
                if c and n and (section_chapter is None or c == section_chapter):
                    chapter = c
                    section_chapter = c
                    qualified = qualified or bool(match[1])
                    step = 0
                    current = Exercise(c, n, kind, ordinal)
                    exercises.append(current)
            if current is not None:
                current.parts.append(piece)
                page = _page(block)
                if page is not None and page > 0:
                    current.pages.add(page)
                    current.page_parts.setdefault(page, []).append(piece)
                else:
                    current.unlocated = True
    return exercises


@lru_cache(maxsize=32)
def _source_hash(path: str, mtime: int, size: int) -> str:
    # mtime and size invalidate the bounded cache when a source changes.
    return source_hash_from_path(Path(path))


@lru_cache(maxsize=8)
def _parsed(path: str, mtime: int, size: int) -> tuple[Exercise, ...]:
    blocks = json.loads(Path(path).read_text(encoding="utf-8"))
    return tuple(collect_exercises(blocks)) if isinstance(blocks, list) else ()


def _parse_for(
    source: Path, cache_root: Path, *, parser_signature: str | None = None
) -> Path | None:
    stat = source.stat()
    digest = _source_hash(str(source), stat.st_mtime_ns, stat.st_size)
    root = cache_root / digest[:2] / digest
    manifests = sorted(
        root.glob("*/manifest.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True
    )
    for manifest in manifests:
        if manifest.parent.name.startswith(".") or not manifest.resolve().is_relative_to(
            cache_root.resolve()
        ):
            continue
        try:
            meta = json.loads(manifest.read_text(encoding="utf-8"))
            if not isinstance(meta, dict) or meta.get("source_hash") != digest:
                continue
            if parser_signature is not None and (
                manifest.parent.name != parser_signature
                or meta.get("signature") != parser_signature
                or not meta.get("created_at")
            ):
                continue
            files = sorted(manifest.parent.rglob("*_content_list.json"))
            files = [
                p
                for p in files
                if not any(s.startswith(".") for s in p.relative_to(manifest.parent).parts)
                and p.resolve().is_relative_to(manifest.parent.resolve())
            ]
            full = [p for p in files if p.name == "full_content_list.json"]
            if full or files:
                return (full or files)[0]
        except (OSError, ValueError, TypeError):
            continue
    return None


def _scoped_pages(source: Path, key: str, catalog: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Use current indexed page identities; never guess provenance from a filename."""
    import pymupdf

    from deeptutor.services.rag.source_pages import SOURCE_SCHEMA_VERSION, source_digest

    if catalog.get("schema_version") != SOURCE_SCHEMA_VERSION:
        return {}
    digest = source_digest(source)
    with pymupdf.open(source) as pdf:
        if pdf.needs_pass:
            return {}
        page_count = pdf.page_count
    pages = {}
    for row in catalog.get("pages", []):
        if not isinstance(row, dict) or row.get("document_key") != key:
            continue
        index = row.get("page_index")
        if (
            type(index) is not int
            or not 0 <= index < page_count
            or row.get("source_digest") != digest
            or row.get("source_schema_version") != SOURCE_SCHEMA_VERSION
            or not row.get("parser_signature")
        ):
            return {}
        pages[index + 1] = row
    if len({row["parser_signature"] for row in pages.values()}) != 1:
        return {}
    return pages


def lookup_exercises(
    query: str,
    kb_dir: Path,
    cache_root: Path,
    *,
    document_keys: list[str] | None = None,
    storage_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Return exact candidates from ready PDF parses, or allow normal retrieval.

    Sources must belong to the selected KB. Missing structured parses return
    ``None``; supported parses report each number as found, ambiguous or absent.
    Scoped calls additionally require the active index's page catalog and a
    matching completed parser signature. Missing or unlocated evidence falls
    back to normal scoped retrieval; unscoped chat retains parse-only lookup.
    No parse, index, embedding or settings files are created or modified.
    """
    keys, kind = requested_exercises(query)
    if not keys:
        return None
    if len(keys) > MAX_QUESTIONS:
        content = f"本次题号过多，请分批检索，每批不超过 {MAX_QUESTIONS} 题，以免遗漏题干。"
        return {
            "query": query,
            "answer": content,
            "content": content,
            "sources": [],
            "provider": "llamaindex",
            "retrieval_method": "exercise_exact",
            "exercise_status": [],
        }
    scoped = document_keys is not None
    catalog = {}
    if scoped:
        if not document_keys or storage_dir is None:
            return None
        try:
            catalog = json.loads((storage_dir / "source_pages.json").read_text(encoding="utf-8"))
            if not isinstance(catalog, dict):
                return None
        except (OSError, ValueError):
            return None
    candidates = {key: [] for key in keys}
    source_pages: dict[Path, dict[int, dict[str, Any]]] = {}
    supported = False
    raw = kb_dir / "raw"
    sources_in_scope = (
        [raw / key for key in sorted(set(document_keys))] if scoped else sorted(raw.glob(PDF_GLOB))
    )
    for source in sources_in_scope:
        if source.suffix.lower() != ".pdf" or not source.is_file():
            if scoped:
                return None
            continue
        if not source.resolve().is_relative_to(raw.resolve()):
            if scoped:
                return None
            continue
        try:
            pages = {}
            if scoped:
                pages = _scoped_pages(source, source.relative_to(raw).as_posix(), catalog)
                if not pages:
                    return None
                source_pages[source] = pages
            parsed = _parse_for(
                source,
                cache_root,
                parser_signature=next(iter(pages.values()))["parser_signature"] if scoped else None,
            )
            if parsed is None:
                if scoped:
                    return None
                continue
            stat = parsed.stat()
            exercises = _parsed(str(parsed), stat.st_mtime_ns, stat.st_size)
            if not exercises:
                continue
            supported = True
            for exercise in exercises:
                key = (exercise.chapter, exercise.number)
                if key in candidates and (kind is None or exercise.kind == kind):
                    if scoped and (
                        exercise.unlocated
                        or not exercise.pages
                        or not exercise.pages <= pages.keys()
                    ):
                        return None
                    candidates[key].append((source, exercise))
        except (OSError, ValueError, TypeError):
            if scoped:
                return None
            continue
    if not supported or (scoped and any(not matches for matches in candidates.values())):
        return None
    parts = [
        "以下按题号定位现有解析原文；未定位到的题目不代表原书不存在，不能用图号、式号或相似题替代。"
    ]
    sources = []
    statuses = []
    for key, matches in candidates.items():
        label = f"{key[0]}-{key[1]}"
        status = "ambiguous" if len(matches) > 1 else "found" if matches else "not_found"
        statuses.append({"question": label, "status": status, "matches": len(matches)})
        if not matches:
            parts.append(
                f"【{label}】未在当前解析的习题/思考题区域定位到；请核对书籍、章节、题型，必要时检查原页。"
            )
            continue
        if len(matches) > 1:
            parts.append(
                f"【{label}】存在 {len(matches)} 个候选，下面分别标明书名与题型，请勿混合题干。"
            )
        for source, exercise in matches[:4]:
            pages = sorted(exercise.pages)
            page_label = ", ".join(map(str, pages)) or "未知"
            text = "\n\n".join(exercise.parts)
            title = f"{source.name}｜{exercise.kind} {label}｜PDF页 {page_label}"
            note = (
                "\n[本题涉及图示；文本不能代替图形条件，请核对上述原PDF页。]"
                if exercise.images
                else ""
            )
            excerpt = f"【{title}】\n{text}{note}"
            if sum(map(len, parts)) + len(excerpt) > MAX_CONTENT:
                parts.append(
                    f"【{label}】内容超出本次返回长度，请缩小题号范围或检查原PDF页 {page_label}。"
                )
                statuses[-1]["status"] = "needs_single_query"
                continue
            parts.append(excerpt)
            chunk_id = (
                "exercise-"
                + hashlib.sha256(
                    f"{source}:{key}:{exercise.kind}:{exercise.ordinal}".encode()
                ).hexdigest()[:20]
            )
            if scoped:
                for page in pages:
                    meta = source_pages[source][page]
                    evidence = "\n\n".join(exercise.page_parts.get(page, []))
                    sources.append(
                        {
                            **meta,
                            "title": title,
                            "source": str(source),
                            "page": page,
                            "chunk_id": f"{chunk_id}-page-{page}",
                            "score": 1.0,
                            "content": evidence[:200],
                            "evidence_text": evidence[:6000],
                            "question_number": label,
                            "exercise_kind": exercise.kind,
                            "requires_page_review": exercise.images,
                        }
                    )
                continue
            sources.append(
                {
                    "title": title,
                    "content": text[:200],
                    "source": str(source),
                    "page": page_label,
                    "chunk_id": chunk_id,
                    "score": 1.0,
                    "question_number": label,
                    "exercise_kind": exercise.kind,
                    "requires_page_review": exercise.images,
                }
            )
    content = "\n\n".join(parts)
    return {
        "query": query,
        "answer": content,
        "content": content,
        "sources": sources,
        "provider": "llamaindex",
        "retrieval_method": "exercise_exact",
        "exercise_status": statuses,
    }
