"""私人频道的任务工具。执行身份和所属频道只取自本轮上下文。"""

from __future__ import annotations

from abc import abstractmethod
import json
from typing import Any

from deeptutor.capabilities.partner.scope import PartnerScope, require_scope
from deeptutor.capabilities.protocol import PromptBlock
from deeptutor.core.context import UnifiedContext
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult


class TaskExtension:
    name = "partner_tasks"
    owned_tools = ("delegate_task", "list_tasks", "update_task", "cancel_task")

    def is_active(self, context: UnifiedContext) -> bool:
        if context.active_capability != "partner" or context.runtime.private_events:
            return False
        scope = context.extension("partner").get("scope")
        return isinstance(scope, PartnerScope) and bool(scope.user_inputs)

    def pre_loop_seed(self, context):
        return ""

    def system_block(self, context, *, language, prompts):
        return PromptBlock(self.name, prompts["tasks"])

    def augment_kwargs(self, tool_name, kwargs, context):
        if tool_name in self.owned_tools:
            kwargs["_task_context"] = context
        return kwargs


def _text(value, *, required=False) -> str:
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError("Supply the requested text")
    return value.strip()


class _TaskTool(BaseTool):
    @abstractmethod
    def apply(self, tasks, scope: PartnerScope, args: dict[str, Any]): ...

    async def execute(self, **kwargs: Any) -> ToolResult:
        from deeptutor.services.companion.module_service import get_scheduler

        ctx = kwargs.get("_task_context")
        if not isinstance(ctx, UnifiedContext) or not TaskExtension().is_active(ctx):
            return ToolResult(success=False, content="A private conversation is required.")
        scope = require_scope(ctx)
        try:
            receipt = self.apply(get_scheduler().tasks, scope, kwargs)
        except (PermissionError, ValueError, LookupError) as exc:
            return ToolResult(success=False, content=str(exc))
        return ToolResult(content=json.dumps(receipt, ensure_ascii=False), success=True)


def _ids(value):
    if not isinstance(value, list):
        raise ValueError("Supply an array of IDs")
    return [_text(item, required=True) for item in value]


def _select(visible, ids):
    if any(key not in visible for key in ids):
        raise ValueError("Reference unavailable in this conversation")
    return {key: visible[key] for key in ids}


def verify_subagent(ref: str):
    from deeptutor.knowledge.kb_types import SUBAGENT_KB_TYPE
    from deeptutor.multi_user.knowledge_access import resolve_kb_metadata

    meta = resolve_kb_metadata(ref)
    if (
        not meta
        or meta.get("type") != SUBAGENT_KB_TYPE
        or not meta.get("agent_kind")
        or meta["agent_kind"] in {"partner", "partner_group"}
    ):
        raise PermissionError("The connected agent is unavailable in this workspace")


class DelegateTask(_TaskTool):
    def get_definition(self):
        return ToolDefinition(
            name="delegate_task",
            description="Start background work and return an immediate receipt. Use for work the user will revise or track later, long waits, or any explicit background request. Include all materials and the deliverable.",
            parameters=[
                ToolParameter("goal", "string", "What to do and deliver."),
                ToolParameter(
                    "context",
                    "string",
                    "Materials and relevant constraints for this task.",
                    required=False,
                ),
                ToolParameter(
                    "message_ids",
                    "array",
                    "Specific message IDs in this conversation.",
                    required=False,
                ),
                ToolParameter(
                    "file_ids",
                    "array",
                    "Source IDs of attached documents from the conversation.",
                    required=False,
                ),
                ToolParameter(
                    "subagent_id",
                    "string",
                    "When requested, the connection ID of an authorized workspace agent.",
                    required=False,
                ),
                ToolParameter(
                    "include_progress",
                    "boolean",
                    "Create a new task from this turn’s progress, including the current request and completed lookups or other tool results.",
                    required=False,
                ),
            ],
        )

    def apply(self, tasks, scope, args):
        goal = _text(args.get("goal"), required=True)
        context = _text(args.get("context", ""))
        progress = args.get("include_progress", False)
        if not isinstance(progress, bool):
            raise ValueError("include_progress must be a boolean")
        ctx = args["_task_context"]
        materials = {}
        message_ids = _ids(args.get("message_ids", []))
        file_ids = _ids(args.get("file_ids", []))
        agent = _text(args.get("subagent_id", ""))
        if agent:
            verify_subagent(agent)
            materials["subagent_id"] = agent
        if message_ids:
            from deeptutor.services.partners.interaction import get_partner_turn_context

            turn = get_partner_turn_context()
            visible = {item.event_id: item.prompt for item in scope.user_inputs}
            for item in turn.store.messages(scope.session_key, limit=200):
                mid = (item.get("metadata") or {}).get("inbox_message_id")
                if mid and item.get("role") in ("user", "assistant"):
                    visible[mid] = item.get("content", "")
            materials["messages"] = _select(visible, message_ids)
        if file_ids:
            materials["files"] = _select(ctx.metadata.get("source_index", {}), file_ids)
        if progress:
            materials["handoff"] = {
                "inputs": [item.prompt for item in scope.user_inputs],
                "steps": ctx.extension("partner").get("completed_steps", []),
            }
        key = json.dumps(
            [scope.user_inputs[-1].event_id, goal, context, message_ids, file_ids, progress, agent]
        )
        return tasks.delegate(scope.user_inputs[0], key, goal, context=context, materials=materials)


class ListTasks(_TaskTool):
    def get_definition(self):
        return ToolDefinition(
            name="list_tasks",
            description="List existing tasks and the current turn’s progress separately. To transfer the current turn’s progress, use delegate_task with include_progress=true.",
            parameters=[ToolParameter("task_id", "string", "A task receipt ID.", required=False)],
        )

    def apply(self, tasks, scope, args):
        steps = args["_task_context"].extension("partner").get("completed_steps", [])
        return {
            "tasks": tasks.list(scope.user_inputs[0], _text(args.get("task_id", ""))),
            "current_turn_progress": {
                "completed_tools": [step["tool"] for step in steps] + ["list_tasks"],
                "can_handoff": True,
            },
        }


class UpdateTask(_TaskTool):
    def get_definition(self):
        return ToolDefinition(
            name="update_task",
            description="Append a request to a task. The receipt shows received and applied revisions.",
            parameters=[
                ToolParameter("task_id", "string", "A task receipt ID."),
                ToolParameter("instruction", "string", "The additional request."),
            ],
        )

    def apply(self, tasks, scope, args):
        return tasks.update(
            scope.user_inputs[0],
            _text(args.get("task_id"), required=True),
            _text(args.get("instruction"), required=True),
            operation_id=scope.user_inputs[-1].event_id,
        )


class CancelTask(_TaskTool):
    def get_definition(self):
        return ToolDefinition(
            name="cancel_task",
            description="Request that a background task stop. Report the returned status.",
            parameters=[ToolParameter("task_id", "string", "A task receipt ID.")],
        )

    def apply(self, tasks, scope, args):
        return tasks.cancel(scope.user_inputs[0], _text(args.get("task_id"), required=True))
