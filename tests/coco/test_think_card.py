from __future__ import annotations

import asyncio

import pytest

from deeptutor.coco import think_card
from deeptutor.coco.think_card import (
    MAX_CARD_CHARS,
    NO_CARD,
    ThinkCard,
    build_prompt,
    make_card,
    parse_card,
    split_data_url,
    throttled,
    worth_asking,
)


def test_short_replies_without_a_picture_skip_the_model() -> None:
    assert not worth_asking("4", has_image=False)
    assert not worth_asking("对的", has_image=False)
    assert worth_asking("", has_image=True)
    assert worth_asking("为什么要除以四呢", has_image=False)


def test_cards_read_only_a_clear_yes() -> None:
    assert parse_card(
        '{"show": true, "kind": "注意", "text": "看清每条线上有几个圆圈"}'
    ) == ThinkCard(show=True, kind="注意", text="看清每条线上有几个圆圈")
    assert parse_card('好的：{"show": true, "text": "先数一数"}').kind == "想一想"
    assert parse_card('{"show": false, "text": "x"}') == NO_CARD
    assert parse_card('{"show": "true", "text": "x"}') == NO_CARD
    assert parse_card('{"show": true, "text": ""}') == NO_CARD
    assert parse_card("not json") == NO_CARD


def test_long_cards_are_clipped() -> None:
    card = parse_card('{"show": true, "text": "%s"}' % ("想" * 200))
    assert len(card.text) == MAX_CARD_CHARS and card.text.endswith("…")


def test_data_urls_are_split_and_non_images_refused() -> None:
    assert split_data_url("data:image/jpeg;base64,QUJD") == ("QUJD", "image/jpeg")
    assert split_data_url("QUJD") == ("QUJD", "image/png")
    assert split_data_url("data:text/plain;base64,QUJD") is None
    assert split_data_url("data:image/png;base64,***") is None


def test_double_requests_are_throttled(monkeypatch) -> None:
    monkeypatch.setattr(think_card, "_last_request", {})
    assert not throttled("u1", now=100.0)
    assert throttled("u1", now=101.0)
    assert not throttled("u2", now=101.0)
    assert not throttled("u1", now=104.0)


def test_prompt_carries_the_last_tutor_lines_and_the_new_message() -> None:
    prompt = build_prompt("这题不会", "x" * 1000 + "上一条结尾")
    assert prompt.endswith("这题不会") and "上一条结尾" in prompt and "x" * 700 not in prompt
    assert "只发了一张图片" in build_prompt("", "")


@pytest.fixture
def fake_complete(monkeypatch):
    calls: list[dict] = []

    async def complete(**kwargs):
        calls.append(kwargs)
        return calls_reply[0]

    calls_reply = ['{"show": true, "kind": "想一想", "text": "先找一找哪些圆圈在两条线上"}']
    monkeypatch.setattr("deeptutor.services.llm.complete", complete)
    return calls, calls_reply


def test_make_card_sends_the_picture(fake_complete) -> None:
    calls, _ = fake_complete
    card = asyncio.run(make_card("这题不会", image="data:image/png;base64,QUJD"))
    assert card.show and card.text.startswith("先找一找")
    assert calls[0]["image_data"] == "QUJD" and calls[0]["image_mime_type"] == "image/png"


def test_make_card_skips_short_answers_without_calling(fake_complete) -> None:
    calls, _ = fake_complete
    assert asyncio.run(make_card("4")) == NO_CARD
    assert calls == []


def test_make_card_failures_mean_no_card(monkeypatch) -> None:
    async def broken(**kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr("deeptutor.services.llm.complete", broken)
    assert asyncio.run(make_card("为什么要除以四呢")) == NO_CARD


def test_make_card_gives_up_after_the_timeout(monkeypatch) -> None:
    async def slow(**kwargs):
        await asyncio.sleep(5)
        return "{}"

    monkeypatch.setattr("deeptutor.services.llm.complete", slow)
    monkeypatch.setattr(think_card, "TIMEOUT_SECONDS", 0.05)
    assert asyncio.run(make_card("为什么要除以四呢")) == NO_CARD
