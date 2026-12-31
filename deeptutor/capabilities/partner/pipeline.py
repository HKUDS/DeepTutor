"""在公共循环上加载学伴的人格和交流方式。"""

from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
from deeptutor.capabilities.partner.scope import PartnerScope
from deeptutor.core.capability_protocol import CapabilityPrerequisiteError
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.providers.view import ProviderToolView
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from deeptutor.runtime.stream_bus import StreamBus


class PartnerLoopPipeline(AgenticLoopPipeline):
    prompt_module = "partner"
    prompt_agent = "personal_agent"
    prompt_base_module = "chat"
    prompt_base_agent = "agentic_chat"

    def __init__(self, *, language: str, scope: PartnerScope) -> None:
        super().__init__(language=language, event_source="partner", emit_result=False)
        self.check = scope.proactive
        self.guard_tools = scope.begin_tool is not None

    def _native_compatibility_reason(self) -> str:
        if self.check or self.guard_tools:
            return "Companion turns verify the lease before model and tool calls."
        return super()._native_compatibility_reason()

    async def prepare_model_request(self, context, stream, messages):
        if self.check:
            self.check.check_current()
            if self.check.reserve_request and not self.check.reserve_request():
                self.check.budget_exhausted = True
                raise CapabilityPrerequisiteError("Observation request limit reached.")
        return []

    async def _emit_protocol_fallback_final_response(self, stream: StreamBus, content: str) -> None:
        # 公共循环在空答复重试耗尽后会生成一段给用户看的错误提示。
        if self.check and not self.check.quiet:
            raise CapabilityPrerequisiteError("The companion produced no usable reply.")
        await super()._emit_protocol_fallback_final_response(stream, content)

    async def _prepare_deferred_tools(self, context: UnifiedContext) -> None:
        if not self.check:
            await super()._prepare_deferred_tools(context)
            return
        # 候选执行只注册本轮允许的读取操作。模型即使猜到其他工具名也无法调用。
        registry = ToolRegistry()
        from deeptutor.services.companion.daily_question import is_daily_question

        names = ["partner_read", "partner_search"]
        daily = is_daily_question(self.check.trigger)
        if daily:
            names.append("select_daily_question")
        if self.check.can_follow_up and not daily:
            names.append("set_follow_up")
        if self.check.optional:
            names.append("stay_quiet")
        if self.check.revisit_limit:
            names.append("check_later")
        for tool in self.registry.get_enabled(names):
            registry.register(tool)
        self._tool_view = ProviderToolView.empty(registry)

    def _compose_enabled_tools(self, context: UnifiedContext) -> list[str]:
        if self.check:
            return self.tool_lookup.list_tools()
        return super()._compose_enabled_tools(context)
