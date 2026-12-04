from __future__ import annotations

import asyncio
import base64
import io
from pathlib import Path
import sys
from typing import Any

from PIL import Image
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import digitize_materials as dm  # noqa: E402


def _png(path: Path, size: tuple[int, int] = (40, 60)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, "white").save(path)
    return path


class _FakeLlm:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, prompt: str, **kwargs: Any) -> str:
        self.calls.append({"prompt": prompt, **kwargs})
        if kwargs.get("image_data"):
            return f"```markdown\n## 例{len(self.calls)}\n内容\n```"
        return "未发现问题"


def test_pages_are_in_natural_order_with_page_labels(tmp_path: Path) -> None:
    for n in (10, 2, 1):
        _png(tmp_path / f"讲义_{n}.png")
    (tmp_path / "说明.txt").write_text("x", encoding="utf-8")
    pages = dm.collect_pages([tmp_path], "Q11-教师版", tmp_path / "r")
    assert [p.path.name for p in pages] == ["讲义_1.png", "讲义_2.png", "讲义_10.png"]
    assert pages[2].label == "Q11-教师版 第3页"


def test_single_image_keeps_plain_title(tmp_path: Path) -> None:
    pages = dm.collect_pages([_png(tmp_path / "卡.png")], "知识卡", tmp_path / "r")
    assert pages[0].label == "知识卡"


def test_missing_source_is_reported(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="nope"):
        dm.collect_pages([tmp_path / "nope"], "t", tmp_path / "r")
    with pytest.raises(FileNotFoundError, match="没有找到"):
        dm.collect_pages([tmp_path], "t", tmp_path / "r")


def test_encode_downscales_large_pages(tmp_path: Path) -> None:
    data = dm.encode_page(_png(tmp_path / "big.png", (3801, 5379)))
    with Image.open(io.BytesIO(base64.b64decode(data))) as image:
        assert max(image.size) == dm.MAX_EDGE
        assert image.format == "JPEG"


def test_strip_fences() -> None:
    assert dm.strip_fences("```markdown\n## 例1\n```") == "## 例1"
    assert dm.strip_fences("## 例1\n```coco-bars\nx\n```") == "## 例1\n```coco-bars\nx\n```"


def test_digitize_assembles_pages_and_uses_cache(tmp_path: Path) -> None:
    for n in (1, 2):
        _png(tmp_path / "src" / f"p{n}.png")
    pages = dm.collect_pages([tmp_path / "src"], "Q11-教师版", tmp_path / "r")
    llm = _FakeLlm()
    document, check = asyncio.run(dm.digitize(pages, "讲义", "Q11-教师版", tmp_path / "c", llm))
    assert document.startswith("# Q11-教师版\n")
    assert "<!-- 原件：p1.png -->\n## 例1" in document
    assert "```" not in document
    assert check == "未发现问题"
    assert any("Q11-教师版 第2页" in call["prompt"] for call in llm.calls[:2])
    assert document in llm.calls[-1]["prompt"]

    again = _FakeLlm()
    asyncio.run(dm.digitize(pages, "讲义", "Q11-教师版", tmp_path / "c", again))
    assert len(again.calls) == 2  # pages from cache; headings + check run


def test_cache_key_changes_with_kind(tmp_path: Path) -> None:
    page = dm.Page(_png(tmp_path / "p.png"), "a", "p.png")
    assert dm.cache_key(page, "讲义") != dm.cache_key(page, "知识卡")


def test_cache_key_for_text_follows_content(tmp_path: Path) -> None:
    path = tmp_path / "n.md"
    one, two = dm.Page(path, "a", "n.md", "甲"), dm.Page(path, "a", "n.md", "乙")
    assert dm.cache_key(one, "讲义") != dm.cache_key(two, "讲义")


def test_markdown_source_is_one_text_part(tmp_path: Path) -> None:
    note = tmp_path / "补充题.md"
    note.write_text("### 第一题\n题目……\n\n思路：……", encoding="utf-8")
    pages = dm.collect_pages([note], "Q11-补充题", tmp_path / "r")
    assert len(pages) == 1
    assert pages[0].label == "Q11-补充题" and pages[0].origin == "补充题.md"
    assert pages[0].text is not None and "第一题" in pages[0].text


def test_gbk_text_and_mixed_sources(tmp_path: Path) -> None:
    note = tmp_path / "笔记.txt"
    note.write_bytes("平均数笔记".encode("gbk"))
    pages = dm.collect_pages([_png(tmp_path / "p.png"), note], "t", tmp_path / "r")
    assert [p.label for p in pages] == ["t 第1页", "t 第2部分"]
    assert pages[1].text == "平均数笔记"


def test_split_text_cuts_at_blank_lines() -> None:
    blocks = ["甲" * 40, "乙" * 40, "丙" * 40]
    parts = dm.split_text("\n\n".join(blocks), limit=90)
    assert parts == [f"{blocks[0]}\n\n{blocks[1]}", blocks[2]]
    assert dm.split_text("   \n\n  ") == []


def test_text_part_is_reformatted_without_image(tmp_path: Path) -> None:
    page = dm.Page(tmp_path / "n.md", "Q11-补充题", "n.md", "第一题：3个数平均20")
    llm = _FakeLlm()
    asyncio.run(dm.transcribe_page(page, "讲义", tmp_path / "c", llm))
    call = llm.calls[0]
    assert "image_data" not in call
    assert "第一题：3个数平均20" in call["prompt"] and "Q11-补充题" in call["prompt"]


def test_existing_document_is_not_overwritten(tmp_path: Path) -> None:
    doc, _ = dm.output_paths(tmp_path, "t")
    doc.write_text("手工改过", encoding="utf-8")
    with pytest.raises(FileExistsError, match="--force"):
        asyncio.run(dm.run([tmp_path], "t", "讲义", tmp_path, force=False))
    assert doc.read_text(encoding="utf-8") == "手工改过"


def test_existing_document_can_be_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Adding a PDF later re-runs step 2: the already-checked 整理稿 is left alone."""
    doc, _ = dm.output_paths(tmp_path, "t")
    doc.write_text("手工改过", encoding="utf-8")
    code = asyncio.run(dm.run([tmp_path], "t", "讲义", tmp_path, False, skip_existing=True))
    assert code == 0
    assert "已整理过，跳过" in capsys.readouterr().out
    assert doc.read_text(encoding="utf-8") == "手工改过"


def test_check_report_is_outside_the_import_folder(tmp_path: Path) -> None:
    doc, check = dm.output_paths(tmp_path, "t")
    assert doc.parent == tmp_path and check.parent != tmp_path


def test_pdf_pages_are_rendered_and_labelled(tmp_path: Path) -> None:
    import pymupdf

    pdf = tmp_path / "src" / "讲义.pdf"
    pdf.parent.mkdir()
    with pymupdf.open() as document:
        for _ in range(2):
            document.new_page()
        document.save(pdf)
    pages = dm.collect_pages([pdf.parent], "Q12", tmp_path / "r")
    assert [p.origin for p in pages] == ["讲义.pdf 第1页", "讲义.pdf 第2页"]
    assert all(p.path.is_file() and p.path.suffix == ".png" for p in pages)
    assert pages[1].label == "Q12 第2页"


def test_failed_check_keeps_transcript_and_says_so(tmp_path: Path) -> None:
    _png(tmp_path / "src" / "p1.png")
    pages = dm.collect_pages([tmp_path / "src"], "t", tmp_path / "r")

    async def llm(prompt: str, **kwargs: Any) -> str:
        if kwargs.get("image_data"):
            return "## 例1"
        if "目录" in prompt:
            return "无"
        raise RuntimeError("模型回答太长被截断")

    document, check = asyncio.run(dm.digitize(pages, "讲义", "t", tmp_path / "c", llm))
    assert "## 例1" in document
    assert "自动复核没有完成" in check and "截断" in check


def test_check_batches_keep_whole_sections_under_the_limit() -> None:
    doc = "# t\n\n## 例1\n" + "甲" * 30 + "\n## 例2\n" + "乙" * 30 + "\n## 例3\n短\n"
    batches = dm.check_batches(doc, limit=50)
    # 例1 (with the title) fills a batch; 例2 + the short 例3 fit together.
    assert [b.count("## 例") for b in batches] == [1, 2]
    assert batches[0].startswith("# t") and "## 例3\n短" in batches[1]
    assert "".join(batches) == doc
    assert dm.check_batches(doc, limit=10_000) == [doc]


def _sections_doc(n: int) -> str:
    return "# t\n" + "".join(f"## 例{i}\n" + "数" * 40 + "\n" for i in range(1, n + 1))


def test_check_runs_per_batch_and_merges_findings() -> None:
    prompts: list[str] = []

    async def llm(prompt: str, **kwargs: Any) -> str:
        prompts.append(prompt)
        return "- **例2** — 12×5 算错" if "## 例2" in prompt else "未发现问题"

    check = asyncio.run(dm.check_document(_sections_doc(3), llm, limit=60))
    assert len(prompts) == 3
    assert all("不要报成缺失" in p for p in prompts)  # each batch knows it is a part
    assert check == "- **例2** — 12×5 算错"

    async def clean(prompt: str, **kwargs: Any) -> str:
        return "未发现问题"

    assert asyncio.run(dm.check_document(_sections_doc(3), clean, limit=60)) == "未发现问题"


def test_one_failed_batch_names_its_problems_and_keeps_the_rest() -> None:
    async def llm(prompt: str, **kwargs: Any) -> str:
        if "## 例2" in prompt:
            raise RuntimeError("stream stalled")
        return "- **例3** — 缺条件" if "## 例3" in prompt else "未发现问题"

    check = asyncio.run(dm.check_document(_sections_doc(3), llm, limit=60))
    assert "自动复核没有完成" in check and "例2" in check and "stream stalled" in check
    assert "- **例3** — 缺条件" in check


def test_page_error_names_the_page(tmp_path: Path) -> None:
    page = dm.collect_pages([_png(tmp_path / "第7页.png")], "t", tmp_path / "r")[0]

    async def llm(prompt: str, **kwargs: Any) -> str:
        raise RuntimeError("模型没有返回内容")

    with pytest.raises(RuntimeError, match="第7页.png"):
        asyncio.run(dm.transcribe_page(page, "讲义", tmp_path / "c", llm))


DOC = """# Q11-教师版
### Practice
## 题1
> 出处：x
**题目**
甲乙丙三人
## 例题6
一次考试
## 知识点：三量关系
总数÷份数
"""


def test_outline_lists_headings_with_body_start() -> None:
    rows = dm.outline(DOC).splitlines()
    assert rows[0] == "1\t###\tPractice\t"
    assert rows[1] == "2\t##\t题1\t甲乙丙三人"
    assert all(not row.startswith("0\t") for row in rows)


def test_apply_headings_renames_and_flattens() -> None:
    answer = "2\tPractice 第1题\n6\t## Practice 第6题\n99\tx\n1\t乱改\n说明"
    result = dm.apply_headings(DOC, answer)
    lines = result.splitlines()
    assert lines[0] == "# Q11-教师版"
    assert lines[1] == "**Practice**"
    assert lines[2] == "## Practice 第1题"
    assert lines[6] == "## Practice 第6题"
    assert "## 知识点：三量关系" in lines
