"""Turn teaching material (PNG/JPG/PDF pages, or MD/TXT notes) into knowledge-base Markdown.

The knowledge base indexes text only: page images and scanned PDFs are
silently skipped. This script reads each page with the LLM configured in
DeepTutor (Claude, a vision model), transcribes it into Markdown with one
heading per problem or knowledge point, then runs a second pass that
recomputes every answer and lists what a person should check against the
original pages.

MD/TXT sources (e.g. solutions worked out with another AI) are not
transcribed but reformatted into the same layout, keeping every solving
step, and go through the same recompute check.

Output (``--out-dir``, normally ``data/coco/lessons/<grade>/<lesson>/materials``)::

    <title>.md          the transcript, imported into the knowledge base
    核对/<title>.md      the check list, for a person; not imported
    .cache/             one transcript per page, so re-runs only pay for new pages

An existing ``<title>.md`` is never overwritten without ``--force``, so hand
corrections are not lost.

Usage (from the DeepTutor-CoCo root, deeptutor conda env)::

    python -X utf8 coco/tools/digitize_materials.py ^
        --source "D:/.../四年级-Q11平均数II/教师版png" ^
        --title Q11平均数II-教师版 --kind 讲义 ^
        --out-dir data/coco/lessons/四年级/Q11平均数II/materials
"""

from __future__ import annotations

import argparse
import asyncio
import base64
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
TEXT_SUFFIXES = frozenset({".md", ".markdown", ".txt"})
# A long text source is sent in parts of about this size, cut at blank lines,
# so each reformatted part stays well under PAGE_MAX_TOKENS.
TEXT_PART_CHARS = 6000
# Long edge sent to the model. Larger images are downscaled by the API anyway;
# at this size a full A4 page of 小学 print is still clearly legible.
MAX_EDGE = 1568
JPEG_QUALITY = 90
# Scanned PDF pages are rendered at this resolution before downscaling.
PDF_DPI = 200
CONCURRENCY = 4
# Output caps. Thinking counts against them, so they are generous; an answer
# cut off at the cap is an error rather than a silently shortened page.
PAGE_MAX_TOKENS = 16000
CHECK_MAX_TOKENS = 32000
# Characters of transcript per check request (a few problems), so the model
# starts answering well inside the provider's 90 s stream-idle timeout.
CHECK_PART_CHARS = 4000
UNCLEAR = "【看不清】"
# Bump when a prompt changes so cached pages are transcribed again.
PROMPT_VERSION = "2"

Llm = Callable[..., Awaitable[str]]

_COMMON_RULES = f"""\
- 只输出 Markdown，不要任何开场白或说明。
- 只转写页面上真有的内容：逐字照抄，一个字也不添、不删、不改；不自己解题、不纠正原文。
- 忽略页眉页脚、logo、页码、水印和装饰图案。
- 算式用 ×、÷、=、＋、－ 这些普通符号，不用 LaTeX。
- 表格转成 Markdown 表格。
- 示意图（柱形图、线段图、方格图等）写成一段文字，以「图：」开头，写清画了哪几部分、每部分的数和标注、虚线或箭头表示什么。
- 看不清或拿不准的字写成 {UNCLEAR}，绝不要猜。"""

PROMPTS = {
    "讲义": f"""\
这是一页小学数学讲义（题目、答案、解析），来源标记是「{{label}}」。把它转写成 Markdown：
- 每道题一个二级标题，用书上的题号和栏目，例如「## 例题2」「## 练习3」「## Warm Up」。标题下第一行写「> 出处：{{label}}」。
- 题目下依次用 **题目**、**答案**、**解析** 三个小标签，原文逐字照抄，小问保留 (1)(2) 编号。
- 知识点、公式、方法总结用「## 知识点：名称」做标题，下面同样写「> 出处：{{label}}」。
- 页面开头如果是上一页题目的接续（没有新题号，直接是答案、解析或图），不要加新标题，直接接着写。
{_COMMON_RULES}""",
    "知识卡": f"""\
这是一张小学数学知识卡片，来源标记是「{{label}}」。把它转写成 Markdown：
- 每个知识点一个二级标题「## 知识点：名称」，名称前带上卡片标题（如「第11讲平均数问题·三量关系」），标题下第一行写「> 出处：{{label}}」。
- 定义、注意事项、公式逐条列出，保留原来的编号；颜色或加粗强调的词用 **加粗**。
{_COMMON_RULES}""",
}

TEXT_PROMPT = """\
下面是一份已经写好的小学数学资料（来源标记「{label}」），可能是和 AI 一起整理的解题笔记，格式不统一。
把它改写成统一格式的 Markdown：
- 每道题一个二级标题，原文有题号或题名就沿用，例如「## 补充题1：两班平均分求人数」。标题下第一行写「> 出处：{label}」；原文写了来源（如某练习册第几页），接在后面写成「> 出处：{label}（原出处：…）」。
- 题目下依次用 **题目**、**答案**、**解析** 三个小标签。原文没有答案就写「（原文没有答案）」，不要自己补。
- 解析保留原文的每一步思路和每个算式，不删、不合并、不改说法；只调整格式。原文算错了也照抄，不要改。
- 知识点、方法总结用「## 知识点：名称」做标题，下面同样写出处。
- 只输出 Markdown，不要开场白；算式用 ×、÷、=、＋、－，不用 LaTeX。

---

{text}"""

SYSTEM_PROMPT = "你是认真细致的教辅整理员，把扫描页一字不差地转成 Markdown。"

HEADINGS_PROMPT = """下面是一份小学数学讲义的目录：按顺序列出了每个标题（行号、级别、标题、正文开头）。
这份讲义是一页一页分开转写的，所以题目标题不统一，有的只剩「## 2」「## 题3」，有的被误写成「例题6」「练习4」。
书上的规律是：栏目名（如 Exploration4、Practice、Challenge、Extension1）只在栏目开头出现一次，后面的题只有题号。

请给每个二级标题（##）起一个完整、统一的新标题：
- 题目：「栏目名 第N题」，例如「Practice 第6题」「Exploration4 第2题」「Challenge 第1题」。栏目只有一道题时只写栏目名，例如「Warm Up」「Showtime1」。
- 栏目名从前面最近的栏目推断；拿不准就保留原标题。
- 「知识点：…」开头的标题原样保留。
- 不要编造书上没有的栏目。

只输出需要改的行，每行「行号<TAB>新标题」，不加 #，不要其他文字。都不用改时输出「无」。

{outline}"""

CHECK_PROMPT = f"""\
下面是从扫描页转写、或从笔记整理出来的小学数学资料。资料较长时会分段发给你，这里可能只是其中一段：知识导航、对应表里提到、但本段没有的题，在别的段里，不要报成缺失。你是数学老师，请复核：
1. 每道有答案的题，自己从题目重新算一遍，再逐个核对解析里的每个算式。
2. 找出：算式算错；答案和题目、解析对不上；题目条件缺失或自相矛盾（很可能是转写看错了数字）；推理不严谨；每一处 {UNCLEAR} 和「原文没有答案」。

输出 Markdown 列表，每条一行：「**标题** — 问题 — 请对照原件核对哪里」。只列问题，不要复述没问题的题。
全部没有问题时只输出「未发现问题」。

---

{{document}}"""


@dataclass(frozen=True)
class Page:
    path: Path  # image sent to the model, or the text file a part came from
    label: str
    origin: str  # what a person looks up: the image name, or "x.pdf 第3页"
    text: str | None = None  # set for a part of an MD/TXT source


def read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise RuntimeError(f"{path.name}：不是 UTF-8 或 GBK 编码的文本")


def split_text(text: str, limit: int = TEXT_PART_CHARS) -> list[str]:
    """Cut at blank lines into parts of at most ``limit`` chars (a longer paragraph stays whole)."""
    parts: list[str] = []
    current = ""
    for block in re.split(r"\n\s*\n", text.strip()):
        if current and len(current) + len(block) + 2 > limit:
            parts.append(current)
            current = block
        else:
            current = f"{current}\n\n{block}" if current else block
    if current.strip():
        parts.append(current)
    return parts


def _natural_key(path: Path) -> list[object]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", path.name)]


def render_pdf(pdf: Path, render_dir: Path) -> list[tuple[Path, str]]:
    """Render each PDF page to PNG; returns (image, origin) per page."""
    import pymupdf

    render_dir.mkdir(parents=True, exist_ok=True)
    pages = []
    with pymupdf.open(pdf) as document:
        for number, page in enumerate(document, start=1):
            target = render_dir / f"{pdf.stem}-{number:03d}.png"
            if not target.is_file():
                page.get_pixmap(dpi=PDF_DPI).save(target)
            pages.append((target, f"{pdf.name} 第{number}页"))
    return pages


_Item = tuple[Path, str, str | None]  # (file, origin, text part or None)


def _expand_text(source: Path) -> list[_Item]:
    parts = split_text(read_text_file(source))
    if not parts:
        raise RuntimeError(f"{source.name}：文件是空的")
    if len(parts) == 1:
        return [(source, source.name, parts[0])]
    return [(source, f"{source.name} 第{i}部分", p) for i, p in enumerate(parts, start=1)]


def _expand(source: Path, render_dir: Path) -> list[_Item]:
    suffix = source.suffix.lower()
    if source.is_dir():
        # Folders hold scanned pages; a stray 说明.txt there is not material.
        # Text notes are named on the command line one by one.
        accepted = IMAGE_SUFFIXES | {".pdf"}
        found = sorted(
            (p for p in source.iterdir() if p.suffix.lower() in accepted), key=_natural_key
        )
        return [item for p in found for item in _expand(p, render_dir)]
    if source.is_file() and suffix == ".pdf":
        return [(path, origin, None) for path, origin in render_pdf(source, render_dir)]
    if source.is_file() and suffix in IMAGE_SUFFIXES:
        return [(source, source.name, None)]
    if source.is_file() and suffix in TEXT_SUFFIXES:
        return _expand_text(source)
    raise FileNotFoundError(f"找不到图片、PDF、md/txt 或文件夹：{source}")


def collect_pages(sources: list[Path], title: str, render_dir: Path) -> list[Page]:
    """Pages from the given images/PDFs/text files/folders, in natural order."""
    items = [item for source in sources for item in _expand(source, render_dir)]
    if not items:
        raise FileNotFoundError("没有找到 png/jpg/pdf/md/txt")
    if len(items) == 1:
        path, origin, text = items[0]
        return [Page(path, title, origin, text)]
    pages = []
    for i, (path, origin, text) in enumerate(items, start=1):
        unit = "页" if text is None else "部分"
        pages.append(Page(path, f"{title} 第{i}{unit}", origin, text))
    return pages


def encode_page(path: Path) -> str:
    """Downscale to MAX_EDGE and return base64 JPEG."""
    from PIL import Image

    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((MAX_EDGE, MAX_EDGE))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def cache_key(page: Page, kind: str) -> str:
    if page.text is None:
        digest = hashlib.sha256(page.path.read_bytes())
        digest.update(f"|{kind}|{page.label}|{PROMPT_VERSION}".encode())
    else:
        digest = hashlib.sha256(page.text.encode("utf-8"))
        digest.update(f"|text|{page.label}|{PROMPT_VERSION}".encode())
    return digest.hexdigest()[:24]


def strip_fences(text: str) -> str:
    """Remove a ```markdown wrapper the model sometimes adds."""
    match = re.fullmatch(r"\s*```(?:markdown|md)?\s*\n(.*?)\n```\s*", text, re.DOTALL)
    return (match.group(1) if match else text).strip()


async def ask_llm(prompt: str, *, max_tokens: int, **kwargs: object) -> str:
    """Call DeepTutor's configured LLM; fail loudly on an empty or cut-off answer.

    Streams, because the Anthropic SDK refuses long non-streaming requests.
    """
    from deeptutor.services.llm.factory import stream
    from deeptutor.services.llm.types import StreamOutcome

    outcome = StreamOutcome()
    chunks = [
        chunk async for chunk in stream(prompt, max_tokens=max_tokens, outcome=outcome, **kwargs)
    ]
    text = "".join(chunks).strip()
    if outcome.truncated:
        raise RuntimeError(f"模型回答太长被截断（上限 {max_tokens} tokens）")
    if not text:
        raise RuntimeError("模型没有返回内容")
    return text


async def transcribe_page(page: Page, kind: str, cache_dir: Path, llm: Llm) -> str:
    cached = cache_dir / f"{cache_key(page, kind)}.md"
    if cached.is_file():
        return cached.read_text(encoding="utf-8")
    try:
        if page.text is not None:
            text = await llm(
                TEXT_PROMPT.format(label=page.label, text=page.text),
                system_prompt=SYSTEM_PROMPT,
                max_tokens=PAGE_MAX_TOKENS,
            )
        else:
            text = await llm(
                PROMPTS[kind].format(label=page.label),
                system_prompt=SYSTEM_PROMPT,
                max_tokens=PAGE_MAX_TOKENS,
                image_data=encode_page(page.path),
                image_mime_type="image/jpeg",
                image_filename=page.path.with_suffix(".jpg").name,
            )
    except RuntimeError as exc:
        raise RuntimeError(f"{page.origin}：{exc}") from exc
    text = strip_fences(text)
    if not text:
        raise RuntimeError(f"{page.origin}：模型没有返回内容")
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached.write_text(text + "\n", encoding="utf-8")
    return text


HEADING_LINE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def outline(document: str) -> str:
    """One line per heading: line number, level, heading, start of its body."""
    lines = document.splitlines()
    rows = []
    for number, line in enumerate(lines):
        match = HEADING_LINE.match(line)
        if not match or number == 0:
            continue
        following = []
        for text in lines[number + 1 : number + 8]:
            if HEADING_LINE.match(text):
                break
            if text.strip() and not text.startswith(("> 出处", "<!--", "**")):
                following.append(text.strip())
        body = " ".join(following)
        rows.append(f"{number}\t{match.group(1)}\t{match.group(2)}\t{body[:60]}")
    return "\n".join(rows)


def apply_headings(document: str, answer: str) -> str:
    """Rename ## headings from "line<TAB>title" rows; flatten other levels.

    Only ``##`` headings are problems or knowledge points. Section markers the
    model wrote as ``#``/``###`` become bold lines, so every chunk the
    knowledge base cuts starts at a self-contained ``##`` title.
    """
    lines = document.splitlines()
    for row in answer.splitlines():
        number, _, title = row.partition("\t")
        title = title.strip().lstrip("#").strip()
        if not number.strip().isdigit() or not title:
            continue
        index = int(number)
        if 0 < index < len(lines) and lines[index].startswith("## "):
            lines[index] = f"## {title}"
    for index, line in enumerate(lines[1:], start=1):
        match = HEADING_LINE.match(line)
        if match and match.group(1) != "##":
            lines[index] = f"**{match.group(2)}**"
    return "\n".join(lines) + "\n"


def assemble(title: str, pages: list[Page], texts: list[str]) -> str:
    parts = [f"# {title}", ""]
    for page, text in zip(pages, texts, strict=True):
        parts += [f"<!-- 原件：{page.origin} -->", text.strip(), ""]
    return "\n".join(parts)


async def digitize(
    pages: list[Page], kind: str, title: str, cache_dir: Path, llm: Llm
) -> tuple[str, str]:
    """Return (document, check list)."""
    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def one(page: Page) -> str:
        async with semaphore:
            text = await transcribe_page(page, kind, cache_dir, llm)
            print(f"  ✓ {page.origin}")
            return text

    texts = await asyncio.gather(*(one(page) for page in pages))
    document = assemble(title, pages, list(texts))
    print("  转写完成，正在统一题目标题……")
    try:
        answer = await llm(
            HEADINGS_PROMPT.format(outline=outline(document)),
            system_prompt=SYSTEM_PROMPT,
            max_tokens=PAGE_MAX_TOKENS,
        )
    except RuntimeError as exc:
        print(f"  注意：统一标题没有完成（{exc}），保留原标题")
        answer = ""
    document = apply_headings(document, answer)
    return document, await check_document(document, llm)


def check_batches(document: str, limit: int = CHECK_PART_CHARS) -> list[str]:
    """Cut the document into runs of whole ``##`` sections of at most ``limit`` chars.

    One request for a whole lesson made the model think for minutes before its
    first token, and the provider dropped the stream as stalled after 90 s.
    A section longer than ``limit`` stays whole in a batch of its own.
    """
    units = re.split(r"(?m)^(?=## )", document)
    if len(units) > 1 and not units[0].lstrip().startswith("## "):
        units = [units[0] + units[1], *units[2:]]  # title line rides with the first section
    batches: list[str] = []
    for unit in units:
        if batches and len(batches[-1]) + len(unit) <= limit:
            batches[-1] += unit
        else:
            batches.append(unit)
    return [b for b in batches if b]


def _batch_label(batch: str) -> str:
    titles = re.findall(r"(?m)^## (.+?)\s*$", batch)
    if not titles:
        return "开头部分"
    return titles[0] if len(titles) == 1 else f"{titles[0]} … {titles[-1]}"


async def check_document(document: str, llm: Llm, limit: int = CHECK_PART_CHARS) -> str:
    """Re-derive every answer, a few sections per request; merge the findings."""
    batches = check_batches(document, limit)
    print(f"  正在复核每道题的计算（分 {len(batches)} 批）……")
    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def one(batch: str) -> str:
        async with semaphore:
            try:
                return strip_fences(
                    await llm(
                        CHECK_PROMPT.format(document=batch),
                        system_prompt="你是严谨的小学数学老师。",
                        max_tokens=CHECK_MAX_TOKENS,
                    )
                )
            except RuntimeError as exc:
                # Keep the other batches; say plainly which part was not checked.
                return (
                    f"- **自动复核没有完成**：{_batch_label(batch)}（{exc}）。"
                    "这部分请对照原件逐题核对，或稍后加 --force 重跑。"
                )

    results = await asyncio.gather(*(one(b) for b in batches))
    findings = [r.strip() for r in results if r.strip() and r.strip() != "未发现问题"]
    return "\n".join(findings) if findings else "未发现问题"


def output_paths(out_dir: Path, title: str) -> tuple[Path, Path]:
    return out_dir / f"{title}.md", out_dir / "核对" / f"{title}.md"


async def run(
    sources: list[Path],
    title: str,
    kind: str,
    out_dir: Path,
    force: bool,
    skip_existing: bool = False,
) -> int:
    os.environ.setdefault("DEEPTUTOR_HOME", str(REPO_ROOT))
    doc_path, check_path = output_paths(out_dir, title)
    if doc_path.exists() and not force and skip_existing:
        print(f"已整理过，跳过：{doc_path.name}（要重新整理就加 --force）")
        return 0
    if doc_path.exists() and not force:
        raise FileExistsError(
            f"{doc_path} 已存在（可能有手工改过的内容）。确定要重新生成就加 --force"
        )
    pages = collect_pages(sources, title, out_dir / ".cache" / "pdf")
    print(f"共 {len(pages)} 页，开始转写（已转写过的页直接用缓存）")
    document, check = await digitize(pages, kind, title, out_dir / ".cache", ask_llm)
    check_path.parent.mkdir(parents=True, exist_ok=True)
    doc_path.write_text(document, encoding="utf-8")
    check_path.write_text(f"# {title} 核对清单\n\n{check}\n", encoding="utf-8")
    unclear = document.count(UNCLEAR)
    print(f"已写入 {doc_path}")
    print(f"核对清单 {check_path}")
    if "自动复核没有完成" in check:
        print("注意：自动复核没有完成，原因写在核对清单里")
    print(f"看不清的地方：{unclear} 处" + ("" if unclear == 0 else "，在文件里搜「看不清」"))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--source", type=Path, nargs="+", required=True, help="图片、PDF、md/txt 或文件夹"
    )
    parser.add_argument("--title", required=True, help="资料名，也是输出文件名")
    parser.add_argument("--kind", choices=sorted(PROMPTS), default="讲义")
    parser.add_argument("--out-dir", type=Path, required=True, help="一般是这一讲的 materials 目录")
    parser.add_argument("--force", action="store_true", help="覆盖已有的 md")
    parser.add_argument(
        "--skip-existing", action="store_true", help="已整理过（md 已存在）就跳过，不报错"
    )
    args = parser.parse_args()
    try:
        return asyncio.run(
            run(
                args.source,
                args.title,
                args.kind,
                args.out_dir.resolve(),
                args.force,
                args.skip_existing,
            )
        )
    except (FileNotFoundError, FileExistsError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
