"""The tutor's hidden ```coco-plan solution must never reach the child."""

from __future__ import annotations

import pytest

from deeptutor.coco.plan import strip_plan

PLAN = "```coco-plan\n答案：5 平方厘米\n最短的路：连 BQ\n```\n"


def test_removes_a_closed_plan_and_keeps_the_reply():
    assert strip_plan(PLAN + "\n你试过什么？") == "你试过什么？"


def test_removes_an_unfinished_plan_while_it_streams():
    assert strip_plan("```coco-plan\n答案：5 平方") == ""


def test_keeps_other_fences_and_text_untouched():
    text = "看图：\n\n```coco-figure\n{}\n```\n\n哪条边一样长？"
    assert strip_plan(text) == text


def test_removes_every_plan_in_a_reply():
    text = PLAN + "第一段\n" + PLAN + "第二段"
    assert strip_plan(text) == "第一段\n第二段"


@pytest.mark.parametrize("value", ["", "普通回复"])
def test_plain_text_is_returned_as_is(value):
    assert strip_plan(value) == value


@pytest.mark.asyncio
async def test_tab_completion_never_sees_the_plan(monkeypatch):
    from deeptutor.services import chat_hints

    class Store:
        async def get_session_with_messages(self, _sid):
            return {
                "messages": [
                    {"role": "user", "content": "这道题没思路"},
                    {"role": "assistant", "content": PLAN + "你试过什么？"},
                ]
            }

    monkeypatch.setattr("deeptutor.services.session.get_session_store", lambda: Store())
    material = await chat_hints._collect("s1")
    assert material.transcript == [("user", "这道题没思路"), ("assistant", "你试过什么？")]
