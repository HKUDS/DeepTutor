"""A dated study plan is offered in chat and written only on the user's reply."""

import asyncio
from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest

from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.agentic import DispatchOutcome
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.calendar.store import get_calendar_store


def study_plan(count=2):
    blocks = []
    for index in range(count):
        day = date(2026, 12, 8) + timedelta(days=index // 6)
        hour = 9 + index % 6
        blocks.append(
            {
                "block_id": f"block-{index}",
                "title": f"Practice {index}",
                "start": f"{day}T{hour:02}:00",
                "end": f"{day}T{hour:02}:45",
                "notes": "Solve three problems without hints.",
            }
        )
    return {"plan_id": "exam-prep", "tzid": "Asia/Shanghai", "blocks": blocks}


@pytest.fixture
def chat(monkeypatch):
    monkeypatch.setattr("deeptutor.agents.loop.pipeline.get_llm_config", lambda: None)
    return AgenticChatPipeline(language="en")


async def propose(chat, context, plan):
    name = "propose_calendar_plan"
    context.runtime.wait_for_user_reply = AsyncMock()
    assert name in chat._compose_enabled_tools(context)
    return await chat.tool_lookup.execute(
        name, event_sink=None, **chat._augment_tool_kwargs(name, plan, context)
    )


async def reply(chat, context, result, answer):
    dispatch = DispatchOutcome(
        pause=True,
        pause_tool_call_id="proposal",
        pause_payload={"tool_name": "propose_calendar_plan", "ask_user": result.pause_for_user},
        tool_metadata_by_id={"proposal": result.metadata},
        tool_messages=[{"tool_call_id": "proposal", "content": result.content}],
    )
    context.runtime.wait_for_user_reply = AsyncMock(return_value=answer)
    await chat._await_user_reply_and_resolve(context=context, stream=StreamBus(), dispatch=dispatch)
    return dispatch.tool_messages[0]["content"]


@pytest.mark.asyncio
async def test_plan_preview_cancel_confirm_and_retry(chat, as_user):
    context = UnifiedContext(session_id="study")
    plan = study_plan(156)
    with as_user("alice"):
        store = get_calendar_store()
        preview = await propose(chat, context, plan)
        assert preview.success and preview.pause_for_user
        question = preview.pause_for_user["questions"][0]
        assert "156" in question["prompt"] and "Asia/Shanghai" in question["prompt"]
        assert store.export()[1] == []
        await reply(chat, context, preview, "Cancel")
        assert store.revision() == 0
        # A choice from a different question cannot approve this proposal.
        await reply(
            chat,
            context,
            preview,
            {
                "text": "Add to calendar",
                "answers": [{"questionId": "other", "text": "Add to calendar"}],
            },
        )
        assert store.revision() == 0

        answer = {"answers": [{"questionId": question["id"], "text": "Add to calendar"}]}
        await asyncio.gather(*(reply(chat, context, preview, answer) for _ in range(2)))
        events = store.export()[1]
        assert len(events) == 156 and store.revision() == 1
        first = events[0]
        assert (first.title, first.notes) == ("Practice 0", plan["blocks"][0]["notes"])
        assert (first.start, first.end, first.tzid) == (
            "2026-12-08T01:00:00Z",
            "2026-12-08T01:45:00Z",
            "Asia/Shanghai",
        )
        assert first.reminders == [10]
        assert "09:00" in preview.pause_for_user["calendar_preview"][0]
        again = await propose(chat, context, {**plan, "blocks": list(reversed(plan["blocks"]))})
        assert again.success and not again.pause_for_user and store.revision() == 1
    with as_user("bob"):
        assert get_calendar_store().export()[1] == []
        assert (await propose(chat, context, plan)).pause_for_user


@pytest.mark.asyncio
async def test_only_previewed_new_blocks_are_written(chat, as_user):
    context = UnifiedContext(session_id="study")
    with as_user("alice"):
        plan = study_plan(1)
        plan["reminder_minutes"] = 25
        proposal = await propose(chat, context, plan)
        await reply(chat, context, proposal, "Add to calendar")
        store = get_calendar_store()
        first = store.export()[1][0]
        assert first.reminders == [25]

        expanded = study_plan(2)
        expanded["blocks"][0]["title"] = "Revised title"
        proposal = await propose(chat, context, expanded)
        assert len(proposal.pause_for_user["calendar_preview"]) == 1
        assert store.export()[1][0].title == first.title
        store.delete(first.id)
        await reply(chat, context, proposal, "Add to calendar")
        assert [event.title for event in store.export()[1]] == ["Practice 1"]

        separate = await propose(chat, context, {**expanded, "plan_id": "second-plan"})
        await reply(chat, context, separate, "Add to calendar")
        assert len(store.export()[1]) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["duplicate", "bad-range", "missing-zone", "dst-gap"])
async def test_invalid_block_prevents_the_whole_import(chat, as_user, invalid):
    with as_user("alice"):
        plan = study_plan()
        last = plan["blocks"][-1]
        if invalid == "duplicate":
            last["block_id"] = plan["blocks"][0]["block_id"]
        elif invalid == "bad-range":
            last["end"] = last["start"]
        elif invalid == "missing-zone":
            del plan["tzid"]
        else:
            plan["tzid"] = "America/New_York"
            last.update(start="2026-03-08T02:00", end="2026-03-08T04:00")

        result = await propose(chat, UnifiedContext(session_id="study"), plan)
        assert not result.success and not result.pause_for_user
        assert get_calendar_store().revision() == 0


@pytest.mark.asyncio
async def test_note_plan_reopens_in_another_thread_and_preserves_both_dst_hours(chat, as_user):
    with as_user("alice"):
        plan = study_plan()
        plan["tzid"] = "America/New_York"
        for block, offset in zip(plan["blocks"], ("-04:00", "-05:00"), strict=True):
            block.update(start=f"2026-11-01T01:10{offset}", end=f"2026-11-01T01:40{offset}")

        note = {"note_document_id": "physics"}
        first = UnifiedContext(session_id="first", language="zh", metadata=note)
        proposal = await propose(chat, first, plan)
        assert "-04:00" in proposal.pause_for_user["calendar_preview"][0]
        assert "-05:00" in proposal.pause_for_user["calendar_preview"][1]
        await reply(chat, first, proposal, "加入日历")
        events = get_calendar_store().export()[1]
        assert [event.start for event in events] == ["2026-11-01T05:10:00Z", "2026-11-01T06:10:00Z"]
        other_thread = UnifiedContext(session_id="second", metadata=note)
        assert not (await propose(chat, other_thread, plan)).pause_for_user
        other_note = UnifiedContext(session_id="second", metadata={"note_document_id": "biology"})
        assert (await propose(chat, other_note, plan)).pause_for_user


@pytest.mark.asyncio
async def test_interrupted_batch_rolls_back_and_same_confirmation_can_retry(chat, as_user):
    with as_user("alice"):
        store = get_calendar_store()
        context = UnifiedContext(session_id="study")
        proposal = await propose(chat, context, study_plan())
        with store.connect(write=True) as db:
            db.execute("""CREATE TRIGGER fail_second BEFORE INSERT ON events
                WHEN (SELECT count(*) FROM events) = 1
                BEGIN SELECT RAISE(ABORT, 'interrupted import'); END""")
        assert "interrupted import" in await reply(chat, context, proposal, "Add to calendar")
        assert store.export()[1] == [] and store.revision() == 0
        with store.connect(write=True) as db:
            db.execute("DROP TRIGGER fail_second")
        await reply(chat, context, proposal, "Add to calendar")
        assert len(store.export()[1]) == 2 and store.revision() == 1


@pytest.mark.asyncio
async def test_revisions_are_previewed_explicit_scoped_and_idempotent(chat, as_user):
    context = UnifiedContext(session_id="study")
    with as_user("alice"):
        store = get_calendar_store()
        plan = study_plan(3)
        plan["reminder_minutes"] = 25
        await reply(chat, context, await propose(chat, context, plan), "Add to calendar")
        before = store.export()[1]
        changed = study_plan(4)
        changed["blocks"] = [changed["blocks"][0], changed["blocks"][3]]
        changed["blocks"][0].update(
            title="Rescheduled", start="2026-12-08T08:10", end="2026-12-08T08:40"
        )
        del changed["blocks"][0]["notes"]
        changed.update(update_existing=True, remove_block_ids=["block-1"])
        result = await propose(chat, context, changed)
        rows = result.pause_for_user["calendar_preview"]
        assert len(rows) == 3
        assert "Practice 0" in rows[1] and "Rescheduled" in rows[1] and "08:10" in rows[1]
        assert "Practice 1" in rows[2] and "Remove" in rows[2]
        await reply(chat, context, result, "Cancel")
        await reply(chat, context, result, "Add to calendar")
        await reply(chat, UnifiedContext(session_id="unrelated"), result, "Apply calendar changes")
        assert store.revision() == 1 and store.export()[1] == before
        await reply(chat, context, result, "Apply calendar changes")
        assert store.revision() == 2
        after = store.export()[1]
        assert [item.title for item in after] == ["Rescheduled", "Practice 2", "Practice 3"]
        assert after[0].id == before[0].id and after[0].notes == before[0].notes
        assert after[0].reminders == [25] and after[1] == before[2]
        assert after[0].start == "2026-12-08T00:10:00Z"
        await reply(chat, context, result, "Apply calendar changes")
        assert not (await propose(chat, context, changed)).pause_for_user
        assert store.revision() == 2


@pytest.mark.asyncio
async def test_cancellation_needs_exact_ids_and_a_fresh_preview(chat, as_user):
    with as_user("alice"):
        context = UnifiedContext(session_id="s")
        store = get_calendar_store()
        plan = study_plan()
        await reply(chat, context, await propose(chat, context, plan), "Add to calendar")
        duplicate = await propose(chat, context, dict(plan, remove_block_ids=["block-0"]))
        assert not duplicate.success
        cancel = dict(plan, blocks=[], remove_block_ids=["block-0"])
        assert not (await propose(chat, UnifiedContext(session_id="other"), cancel)).pause_for_user
        result = await propose(chat, context, cancel)
        store.delete(store.export()[1][1].id)
        assert "fresh preview" in await reply(chat, context, result, "Apply calendar changes")
        assert len(store.export()[1]) == 1
        await reply(chat, context, await propose(chat, context, cancel), "Apply calendar changes")
        assert not store.export()[1]
        assert not (await propose(chat, context, cancel)).pause_for_user
    with as_user("bob"):
        assert not (await propose(chat, context, cancel)).pause_for_user


@pytest.mark.asyncio
async def test_plan_revision_rolls_back_updates_and_additions_if_delete_fails(chat, as_user):
    with as_user("alice"):
        context = UnifiedContext(session_id="s")
        store = get_calendar_store()
        await reply(chat, context, await propose(chat, context, study_plan()), "Add to calendar")
        before = store.export()[1]
        edits = study_plan(3)
        edits["blocks"].pop(1)
        edits["blocks"][0]["title"] = "Revised"
        edits.update(update_existing=True, remove_block_ids=["block-1"])
        result = await propose(chat, context, edits)
        with store.connect(write=True) as db:
            db.execute(
                "CREATE TRIGGER deny_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'test conflict'); END"
            )
        assert "test conflict" in await reply(chat, context, result, "Apply calendar changes")
        assert before == store.export()[1] and store.revision() == 1
