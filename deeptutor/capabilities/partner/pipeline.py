"""在公共循环上加载学伴的人格和交流方式。"""

import json

from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
from deeptutor.capabilities.partner.scope import PartnerScope
from deeptutor.core.capability_protocol import CapabilityPrerequisiteError
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.providers.view import ProviderToolView
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from deeptutor.runtime.stream_bus import StreamBus


def completed_steps(calls, dispatch, lookup):
    """交接完整的工具批次。只取对外参数、回执和实际生成的文件引用。"""
    from deeptutor.core.stream import StreamEvent, StreamEventType
    from deeptutor.runtime.agentic.tool_dispatch import _sensitive_arg_names
    from deeptutor.services.session.artifact_attachments import artifact_attachments

    outputs = {msg["tool_call_id"]: msg for msg in dispatch.tool_messages}
    steps = []
    for call in calls:
        key = call.get("id")
        if not key or key not in outputs:
            continue
        name = call.get("name", "")
        try:
            args = json.loads(call.get("arguments") or "{}")
        except (TypeError, ValueError):
            args = {}
        hidden = _sensitive_arg_names(lookup, name)
        inputs = (
            {k: v for k, v in args.items() if k not in hidden and not k.startswith("_")}
            if isinstance(args, dict)
            else {}
        )
        step = {"tool": name, "input": inputs, "output": outputs[key].get("content", "")}
        metadata = dispatch.tool_metadata_by_id.get(key)
        if metadata:
            event = StreamEvent(StreamEventType.TOOL_RESULT, metadata={"tool_metadata": metadata})
            if files := artifact_attachments(event):
                step["files"] = files
        steps.append(step)
    return steps


class PartnerLoopPipeline(AgenticLoopPipeline):
    prompt_module = "partner"
    prompt_agent = "personal_agent"
    prompt_base_module = "chat"
    prompt_base_agent = "agentic_chat"

    def __init__(self, *, language: str, scope: PartnerScope) -> None:
        super().__init__(language=language, event_source="partner", emit_result=False)
        self.check = scope.proactive
        if self.check:
            self._prompt_assembler.runtime_now = self.check.trigger.fired_at
        self.task = scope.task
        self.guard_tools = scope.begin_tool is not None

    def _native_compatibility_reason(self) -> str:
        if self.check or self.guard_tools:
            return "Companion turns verify the lease before model and tool calls."
        return super()._native_compatibility_reason()

    def _build_loop_messages(self, *, context, enabled_tools, **kwargs):
        if not self.task or not self.task.report:
            return super()._build_loop_messages(
                context=context, enabled_tools=enabled_tools, **kwargs
            )
        # 交付回合只组织已有成果。通用工作区提示会让模型再次尝试创建文件。
        from deeptutor.capabilities.protocol import PromptBlock

        self._last_prompt_blocks = [
            PromptBlock("general", self._prompt_assembler._general_block(context)),
            PromptBlock("persona", context.persona_context or ""),
            *self._capability_system_blocks(context, enabled_tools),
        ]
        self._model_turn_start = 1
        return [
            {"role": "system", "content": self._prompt_assembler.render(self._last_prompt_blocks)},
            {"role": "user", "content": context.user_message},
        ]

    async def _dispatch_tool_calls(self, *, tool_calls, context, **kwargs):
        batch = await super()._dispatch_tool_calls(tool_calls=tool_calls, context=context, **kwargs)
        if self.guard_tools and not self.check:
            steps = completed_steps(tool_calls, batch, self.tool_lookup)
            if self.task and not self.task.report:
                self.task.checkpoint(steps)
            elif not self.task:
                context.extension("partner").setdefault("completed_steps", []).extend(steps)
        return batch

    async def prepare_model_request(self, context, stream, messages):
        if self.task:
            self.task.check()
        if self.check:
            self.check.check_current()
            if self.check.reserve_request and not self.check.reserve_request():
                self.check.budget_exhausted = True
                raise CapabilityPrerequisiteError("Observation request limit reached.")
        return []

    async def _emit_protocol_fallback_final_response(self, stream: StreamBus, content: str) -> None:
        # 公共循环在空答复重试耗尽后会生成一段给用户看的错误提示。
        if self.task or (self.check and not self.check.quiet):
            raise CapabilityPrerequisiteError("The companion produced no usable reply.")
        await super()._emit_protocol_fallback_final_response(stream, content)

    async def _prepare_deferred_tools(self, context: UnifiedContext) -> None:
        if self.task and self.task.report:
            self._tool_view = ProviderToolView.empty(ToolRegistry())
            return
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
        if self.task and self.task.report:
            return []
        names = super()._compose_enabled_tools(context)
        if self.task:
            from deeptutor.runtime.agentic.tool_dispatch import PAUSE_LAST_TOOLS

            names = [name for name in names if name not in PAUSE_LAST_TOOLS and name != "cron"]
            self.task.tools = set(names)
        return names
