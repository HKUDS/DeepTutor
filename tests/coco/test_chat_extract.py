"""Turning one conversation into draft practice questions."""

from __future__ import annotations

import asyncio
import base64
import io
import json
from pathlib import Path

from PIL import Image
import pytest

from deeptutor.coco import chat_extract as ce
from deeptutor.coco.chat_sessions import Photo, Turn


def _turns() -> tuple[Turn, ...]:
    return (
        Turn("user", "这题用方程怎么解？", 1.0, (Photo("s", "a1", "image.png"),)),
        Turn("assistant", "先看长方形的长和宽。" + "很长的讲解" * 400, 2.0),
        Turn("user", "46", 3.0),
        Turn("assistant", "对，46 厘米。", 4.0),
    )


def test_transcript_labels_speakers_marks_photos_and_clips_long_replies() -> None:
    text = ce.build_transcript(_turns())
    assert text.startswith("孩子：这题用方程怎么解？［照片1］\n老师：先看长方形")
    assert "孩子：46" in text and "老师：对，46 厘米。" in text
    assert "……（后面省略）" in text
    assert len(text) < ce.REPLY_CHARS + 200


def test_transcript_keeps_the_end_when_the_conversation_is_too_long() -> None:
    turns = tuple(Turn("user", f"第{i}问" + "字" * 300, float(i)) for i in range(200))
    text = ce.build_transcript(turns)
    assert len(text) <= ce.TRANSCRIPT_CHARS + 50
    assert text.startswith("孩子：第0问")  # the question itself is at the start
    assert "第199问" in text and "（中间省略" in text


def _png(path: Path, size: tuple[int, int], colour: str) -> Path:
    Image.new("RGB", size, colour).save(path)
    return path


def test_photos_are_stacked_into_one_image(tmp_path: Path) -> None:
    paths = [
        _png(tmp_path / "a.png", (800, 600), "red"),
        _png(tmp_path / "b.png", (400, 1000), "blue"),
    ]
    data, mime = ce.combine_photos(paths)
    with Image.open(io.BytesIO(base64.b64decode(data))) as image:
        width, height = image.size
    assert mime in ("image/png", "image/jpeg")
    assert width <= 1568 and height <= 1568 and height > width


def test_no_readable_photos_means_no_image(tmp_path: Path) -> None:
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    assert ce.combine_photos([]) is None
    assert ce.combine_photos([bad]) is None


GOOD = {
    "questions": [
        {
            "question": "长方形周长 92 厘米，长比宽多 20 厘米，长是多少？",
            "answer": "56 厘米",
            "explanation": "长＋宽＝46，长－宽＝20。",
            "kind": "填空",
            "solved": "老师带着做出",
            "variant": {
                "question": "长方形周长 60 厘米，长比宽多 10 厘米，长是多少？",
                "answer": "20 厘米",
                "explanation": "长＋宽＝30，长－宽＝10。",
                "kind": "填空",
            },
        },
        {
            "question": "下面哪个是质数？",
            "answer": "B",
            "explanation": "7 只有 1 和它本身两个因数。",
            "kind": "单选",
            "options": ["9", "7", "15"],
            "solved": "自己做出来",
            "variant": None,
        },
    ]
}


def test_parses_questions_and_their_variants() -> None:
    result = ce.parse_drafts("```json\n" + json.dumps(GOOD, ensure_ascii=False) + "\n```")
    assert [(q.origin, q.answer) for q in result.questions] == [
        ("原题", "56 厘米"),
        ("同类题", "20 厘米"),
        ("原题", "B"),
    ]
    first, variant, choice = result.questions
    assert first.solved == "老师带着做出" and variant.solved == ""
    assert variant.group == first.group != choice.group
    assert choice.options == ("9", "7", "15") and choice.kind == "单选"
    assert result.problems == ()


@pytest.mark.parametrize(
    "item, problem",
    [
        ({"question": "", "answer": "1"}, "题目"),
        ({"question": "1+1", "answer": ""}, "答案"),
        ({"question": "选一个", "answer": "E", "kind": "单选", "options": ["1", "2"]}, "选项"),
        ({"question": "选一个", "answer": "A", "kind": "单选", "options": ["1"]}, "选项"),
    ],
)
def test_bad_questions_are_dropped_with_a_reason(item: dict, problem: str) -> None:
    result = ce.parse_drafts(json.dumps({"questions": [item]}))
    assert result.questions == ()
    assert len(result.problems) == 1 and problem in result.problems[0]


def test_unknown_kind_falls_back_to_fill_in_or_short_answer() -> None:
    raw = json.dumps(
        {"questions": [{"question": "q", "answer": "1\n2", "kind": "计算"}]}, ensure_ascii=False
    )
    (question,) = ce.parse_drafts(raw).questions
    assert question.kind == "简答"


def test_no_questions_is_fine() -> None:
    assert ce.parse_drafts('{"questions": []}') == ce.Extraction((), ())


@pytest.mark.parametrize("raw", ["", "我看不出题目", "[1, 2]", '{"questions": "x"}'])
def test_unreadable_reply_is_an_error(raw: str) -> None:
    with pytest.raises(ValueError):
        ce.parse_drafts(raw)


def test_extract_sends_transcript_and_photo(tmp_path: Path) -> None:
    photo = _png(tmp_path / "p.png", (300, 200), "white")
    seen: dict = {}

    async def fake_llm(prompt: str, **kwargs: object) -> str:
        seen.update(kwargs, prompt=prompt)
        return json.dumps(GOOD, ensure_ascii=False)

    result = asyncio.run(ce.extract(_turns(), [photo], llm=fake_llm))
    assert len(result.questions) == 3
    assert "孩子：这题用方程怎么解？" in seen["prompt"]
    assert seen["image_data"] and seen["system_prompt"] == ce.SYSTEM_PROMPT
    assert "依次是照片1" in seen["prompt"]


def test_extract_without_photos_sends_no_image() -> None:
    seen: dict = {}

    async def fake_llm(prompt: str, **kwargs: object) -> str:
        seen.update(kwargs)
        return '{"questions": []}'

    asyncio.run(ce.extract(_turns(), [], llm=fake_llm))
    assert "image_data" not in seen


def test_extract_skips_a_conversation_without_her_messages() -> None:
    async def fake_llm(prompt: str, **kwargs: object) -> str:
        raise AssertionError("no model call expected")

    turns = (Turn("assistant", "你好", 1.0),)
    assert asyncio.run(ce.extract(turns, [], llm=fake_llm)) == ce.Extraction((), ())


def test_originals_keep_valid_photo_numbers_only() -> None:
    raw = json.dumps(
        {
            "questions": [
                {
                    "question": "q",
                    "answer": "1",
                    "photos": [2, 2, 1, 9, 0, "3", True],
                    "variant": {"question": "v", "answer": "2", "photos": [1]},
                }
            ]
        }
    )
    original, variant = ce.parse_drafts(raw, photo_count=3).questions
    assert original.photos == (1, 2)
    assert variant.photos == ()


def test_prompt_names_the_photos_in_the_image(tmp_path: Path) -> None:
    good = _png(tmp_path / "ok.png", (100, 100), "white")
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"x")
    turns = (
        Turn(
            "user",
            "看这三张",
            1.0,
            (Photo("s", "a", "1.png"), Photo("s", "b", "2.png"), Photo("s", "c", "3.png")),
        ),
    )
    seen: dict = {}

    async def fake_llm(prompt: str, **kwargs: object) -> str:
        seen["prompt"] = prompt
        return json.dumps({"questions": [{"question": "q", "answer": "1", "photos": [3]}]})

    result = asyncio.run(ce.extract(turns, [None, bad, good], llm=fake_llm))
    assert "附图里从上到下依次是照片3" in seen["prompt"]
    assert "她一共发了 3 张" in seen["prompt"]
    assert result.questions[0].photos == (3,)
