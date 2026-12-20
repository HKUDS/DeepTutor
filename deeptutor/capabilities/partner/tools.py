"""主动联系时可用的本轮操作。"""

from datetime import datetime, timedelta
from typing import Any

from deeptutor.capabilities.partner.scope import ProactiveCheck
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
from deeptutor.services.companion.attention import MIN_INTERVAL_MINUTES
from deeptutor.services.companion.contracts import FollowUp, Revisit


class SetFollowUpTool(BaseTool):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="set_follow_up",
            description="Propose one progress check after the learner receives this task.",
            parameters=[
                ToolParameter("after", "integer", "Minutes after publication.", minimum=1),
                ToolParameter("reason", "string", "What to check about this task."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        check = kwargs.get("_partner_check")
        if not isinstance(check, ProactiveCheck) or not check.can_follow_up:
            return ToolResult(success=False, content="This task needs follow-up permission.")
        if check.follow_up:
            return ToolResult(success=True, content="本轮已提出一次跟进。")
        after, reason = kwargs.get("after"), kwargs.get("reason")
        if type(after) is not int or after < 1 or not isinstance(reason, str) or not reason.strip():
            return ToolResult(success=False, content="请提供正整数分钟数和本次跟进的目的。")
        latest = datetime.max.replace(tzinfo=check.trigger.fired_at.tzinfo)
        if after > (latest - check.trigger.fired_at) // timedelta(minutes=1):
            return ToolResult(success=False, content="请提供有效日期范围内的分钟数。")
        check.follow_up = FollowUp(after, reason.strip(), check.turn_id)
        return ToolResult(
            success=True, content="已提出跟进，发布时登记。请在最终回复里完整写出本次约定的内容。"
        )


class StayQuietTool(BaseTool):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="stay_quiet",
            description="Finish this check silently. Use when the matter is settled or there is nothing useful to share.",
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        check = kwargs.get("_partner_check")
        if not isinstance(check, ProactiveCheck) or not check.optional:
            return ToolResult(success=False, content="An optional companion check is required.")
        check.quiet = True
        return ToolResult(content="Check complete.", success=True)


class CheckLaterTool(BaseTool):
    """本轮静默并提议新的检查时间。定时器由执行者提交。"""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="check_later",
            description="Wait silently for a specific pending change. Propose one check before the next regular visit.",
            parameters=[
                ToolParameter(
                    "after", "integer", "Minutes from now.", minimum=MIN_INTERVAL_MINUTES
                ),
                ToolParameter("reason", "string", "What new information to look for."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        check = kwargs.get("_partner_check")
        if not isinstance(check, ProactiveCheck) or not check.revisit_limit or check.quiet:
            return ToolResult(
                success=False, content="A current check-in with a review window is required."
            )
        after, reason = kwargs.get("after"), kwargs.get("reason")
        if (
            type(after) is not int
            or not MIN_INTERVAL_MINUTES <= after <= check.revisit_limit
            or not isinstance(reason, str)
            or not 0 < len(reason.strip()) <= 500
        ):
            return ToolResult(
                success=False,
                content="Choose a time within the review window and a brief reason, or call stay_quiet.",
            )
        check.revisit = Revisit(after, reason.strip())
        check.quiet = True
        return ToolResult(content="Review proposed.", success=True)
