"""私人学伴的公共循环扩展。"""

from typing import Any

from deeptutor.capabilities.partner.scope import PartnerScope
from deeptutor.capabilities.protocol import PromptBlock
from deeptutor.core.capability_protocol import CapabilityPrerequisiteError
from deeptutor.core.context import UnifiedContext


class PartnerExtension:
    name = "partner_core"
    owned_tools: tuple[str, ...] = ()

    def is_active(self, context: UnifiedContext) -> bool:
        return context.active_capability == "partner" and isinstance(
            context.extension("partner").get("scope"), PartnerScope
        )

    def system_block(
        self, context: UnifiedContext, *, language: str, prompts: dict[str, Any]
    ) -> PromptBlock | None:
        if context.extension("partner")["scope"].proactive:
            return None
        if task := context.extension("partner")["scope"].task:
            return PromptBlock(
                "partner_task", prompts["task_reply" if task.report else "task_work"]
            )
        return PromptBlock("partner_conversation", prompts["conversation"])

    def pre_loop_seed(self, context: UnifiedContext) -> str:
        from deeptutor.services.companion.channels import Channels
        from deeptutor.services.companion.module_service import get_scheduler

        scope = context.extension("partner")["scope"]
        if scope.task:
            return ""
        channels = Channels(get_scheduler().store, scope.owner_id, scope.partner_id)
        current = channels.active(scope.topic)
        if not (current["name"] or current["notes"]):
            return ""
        if context.language.startswith("zh"):
            return f"当前频道　{current['name'] or '主频道'}\n频道笔记　{current['notes']}".strip()
        return f"Study channel · {current['name'] or 'Main'}\nChannel notes · {current['notes']}".strip()

    def runtime_snapshot(
        self, context: UnifiedContext, *, language: str, prompts: dict[str, Any]
    ) -> PromptBlock | None:
        if context.extension("partner")["scope"].proactive:
            return None
        extra = str(context.extension("partner").get("extra_context") or "").strip()
        if not extra:
            return None
        return PromptBlock("partner_learning", extra)

    def augment_kwargs(
        self, tool_name: str, kwargs: dict[str, Any], context: UnifiedContext
    ) -> dict[str, Any]:
        scope = context.extension("partner")["scope"]
        if (
            scope.task
            and tool_name == "consult_subagent"
            and (ref := scope.task.brief.get("subagent_id"))
        ):
            from deeptutor.capabilities.partner.tasks import verify_subagent

            verify_subagent(ref)
        if scope.task and scope.task.report:
            # 回信的工具注册表为空，未知调用交给公共循环返回工具不可用。
            return kwargs
        begin = scope.begin_tool
        if begin and not begin(tool_name):
            raise CapabilityPrerequisiteError("The companion turn lost its lease.")
        return kwargs


class PartnerProactiveExtension(PartnerExtension):
    name = "partner_proactive"
    owned_tools = ("stay_quiet", "set_follow_up", "select_daily_question", "check_later")

    def is_active(self, context: UnifiedContext) -> bool:
        return (
            super().is_active(context)
            and context.extension("partner")["scope"].proactive is not None
        )

    buffers_visible_output = True

    def pre_loop_seed(self, context: UnifiedContext) -> str:
        # 到期执行同时启用 partner_core，由它统一提供原频道的笔记。
        return ""

    def runtime_snapshot(
        self, context: UnifiedContext, *, language: str, prompts: dict[str, Any]
    ) -> PromptBlock:
        check = context.extension("partner")["scope"].proactive
        return PromptBlock("partner_learning", check.snapshot.to_prompt())

    def system_block(
        self, context: UnifiedContext, *, language: str, prompts: dict[str, Any]
    ) -> PromptBlock:
        check = context.extension("partner")["scope"].proactive
        key = "optional_check" if check.optional else "delivery"
        text = prompts["attention" if check.trigger.trigger_type == "heartbeat_due" else key]
        from deeptutor.services.companion.daily_question import is_daily_question

        daily = is_daily_question(check.trigger)
        if daily:
            text += "\n" + prompts["daily_question"]
        if check.revisit_limit:
            text += "\n" + prompts["offer_revisit"].format(limit=check.revisit_limit)
        if check.can_follow_up and not daily:
            text += "\n" + prompts["offer_follow_up"]
        return PromptBlock("partner_delivery", text)

    def augment_kwargs(
        self, tool_name: str, kwargs: dict[str, Any], context: UnifiedContext
    ) -> dict[str, Any]:
        check = context.extension("partner")["scope"].proactive
        check.check_current()
        from deeptutor.services.companion.daily_question import is_daily_question

        daily = is_daily_question(check.trigger)
        allowed = (
            (tool_name == "stay_quiet" and check.optional)
            or (tool_name == "set_follow_up" and check.can_follow_up and not daily)
            or (tool_name == "select_daily_question" and daily)
            or (tool_name == "check_later" and check.revisit_limit)
        )
        if allowed:
            return {**kwargs, "_partner_check": check}
        return kwargs

    def final_text_override(self, context: UnifiedContext, final_text: str) -> str | None:
        return "" if context.extension("partner")["scope"].proactive.quiet else None
