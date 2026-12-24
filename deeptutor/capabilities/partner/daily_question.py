"""每日一题在主动回合里的选题工具。"""

from typing import Any

from deeptutor.capabilities.partner.scope import ProactiveCheck
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolResult
from deeptutor.services.companion.contracts import delivery_message_id
from deeptutor.services.companion.daily_question import (
    DailyQuestionPick,
    is_daily_question,
    load_daily_question,
    select_daily_question,
)
from deeptutor.services.companion.telemetry import record


class SelectDailyQuestionTool(BaseTool):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="select_daily_question",
            description=(
                "Pick today's question from the learner's own mistakes, due reviews, "
                "or recent study. Call this once before writing the question."
            ),
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        check = kwargs.get("_partner_check")
        if not isinstance(check, ProactiveCheck) or not is_daily_question(check.trigger):
            return ToolResult(success=False, content="This turn is not a daily question.")
        previous = next(
            (
                item
                for item in check.learning_events
                if isinstance(item, dict) and item.get("kind") == "daily_question"
            ),
            None,
        )
        if previous is not None:
            pick = load_daily_question(previous)
            if pick is not None:
                return ToolResult(success=True, content=_reply(pick))
            return ToolResult(
                success=True,
                content="本轮已经选过题目，直接使用上一次工具返回的题目，不要重复选题。",
            )
        from deeptutor.services.companion.module_service import get_scheduler

        recent = [
            str(item.get("question_id") or "")
            for item in get_scheduler().queue.recent_learning_events(
                check.trigger.user_id, "daily_question", 7
            )
            if item.get("question_id")
        ]
        pick = select_daily_question(check.trigger.prompt, recent_question_ids=recent)
        check.learning_events.append(pick.as_event())
        _record_selected(check, pick)
        return ToolResult(success=True, content=_reply(pick))


def _record_selected(check: ProactiveCheck, pick: DailyQuestionPick) -> None:
    # 同一事件重试会再次选题并再记一条，统计时按 event_id 去重。
    record(
        "companion.daily_question.selected",
        check.trigger.companion_id,
        {
            "event_id": check.trigger.event_id,
            "message_id": delivery_message_id(check.trigger.event_id),
            "source": pick.source,
            "question_id": pick.question_id,
            "knowledge_point_id": pick.knowledge_point_id,
        },
    )


def _reply(pick: DailyQuestionPick) -> str:
    if pick.source == "none":
        return (
            "没有可用的学习记录。不要编题。告诉对方先学一点，或请对方指定一个主题。"
            f"出题原因：{pick.reason}"
        )
    topic = pick.topic or "未标注知识点"
    return (
        f"来源：{pick.source}。知识点：{topic}。\n"
        f"出题原因：{pick.reason}\n"
        f"依据的题目：{pick.question}\n"
        "只出一道题，并在给对方的话里说明这个真实原因。不要写出答案。"
        "对方当天不回答时不要追问。"
    )
