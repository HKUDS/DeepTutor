"""执行范围由服务端绑定，在当前 Turn 内使用。"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from deeptutor.core.capability_protocol import CapabilityPrerequisiteError
from deeptutor.core.context import UnifiedContext
from deeptutor.multi_user.context import get_current_user
from deeptutor.services.companion.contracts import (
    COMPANION_SESSION_KEY,
    FollowUp,
    LearningSnapshot,
    Revisit,
    Trigger,
)

if TYPE_CHECKING:
    from deeptutor.services.companion.queue import QueuedEvent
    from deeptutor.services.companion.tasks import TaskRun


class Superseded(CapabilityPrerequisiteError):
    """停止已过时的计算。两个调度器都会把原始信号交还给能力层。"""


@dataclass(slots=True)
class ProactiveCheck:
    trigger: Trigger
    snapshot: LearningSnapshot
    is_current: Callable[[], bool]
    revisit_limit: int = 0
    revisit: Revisit | None = None
    reserve_request: Callable[[], bool] | None = None
    budget_exhausted: bool = False
    quiet: bool = False
    can_follow_up: bool = False
    follow_up: FollowUp | None = None
    turn_id: str = ""
    # 本轮工具写入的记录。运行层只原样保存和传递，不解释其中的内容。
    learning_events: list[dict] = field(default_factory=list)

    @property
    def optional(self) -> bool:
        return self.trigger.conditional or (
            self.trigger.trigger_type in {"custom", "follow_up_due", "heartbeat_due"}
            and self.trigger.agreement_id is None
        )

    def check_current(self) -> None:
        if not self.is_current():
            raise Superseded


@dataclass(frozen=True, slots=True)
class PartnerScope:
    partner_id: str
    owner_id: str
    workspace_id: str
    session_key: str
    proactive: ProactiveCheck | None = None
    begin_tool: Callable[[str], bool] | None = None
    # 首条持有执行权，后续消息由当前 Turn 按收件顺序读入。
    user_inputs: Sequence["QueuedEvent"] = ()
    task: "TaskRun | None" = None

    @property
    def runtime_id(self) -> str:
        # 子智能体的恢复键按任务隔离。用户对话仍使用原频道。
        key = self.task.event.lane_key if self.task and not self.task.report else self.session_key
        return f"partner:{self.partner_id}:{key}"

    @property
    def topic(self) -> str:
        # 旧渠道会话仍用原历史键，调度沿用旧主频道。
        return (
            self.session_key if self.session_key.startswith("companion:") else COMPANION_SESSION_KEY
        )


def require_scope(context: UnifiedContext) -> PartnerScope:
    from deeptutor.services.partners.interaction import get_partner_turn_context

    scope = context.extension("partner").get("scope")
    turn = get_partner_turn_context()
    workspace = context.runtime.workspace
    if (
        not isinstance(scope, PartnerScope)
        or turn is None
        or turn.actor is None
        or turn.partner_id != scope.partner_id
        or turn.actor.id != scope.owner_id
        or get_current_user().id != scope.owner_id
        or workspace is None
        or workspace.workspace_id != scope.workspace_id
        or context.runtime.private_events != (scope.proactive is not None or scope.task is not None)
        or context.session_id != scope.runtime_id
    ):
        raise CapabilityPrerequisiteError("A verified private companion session is required.")
    return scope
