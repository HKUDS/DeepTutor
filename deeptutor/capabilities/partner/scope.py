"""执行范围由服务端绑定，在当前 Turn 内使用。"""

from collections.abc import Callable
from dataclasses import dataclass

from deeptutor.core.capability_protocol import CapabilityPrerequisiteError
from deeptutor.core.context import UnifiedContext
from deeptutor.multi_user.context import get_current_user
from deeptutor.services.companion.contracts import LearningSnapshot, Trigger


class Superseded(CapabilityPrerequisiteError):
    """停止已过时的计算。两个调度器都会把原始信号交还给能力层。"""


@dataclass(slots=True)
class ProactiveCheck:
    trigger: Trigger
    snapshot: LearningSnapshot
    is_current: Callable[[], bool]
    quiet: bool = False

    @property
    def optional(self) -> bool:
        return self.trigger.trigger_type == "custom" and self.trigger.agreement_id is None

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
        or context.runtime.private_events != (scope.proactive is not None)
        or context.session_id != f"partner:{scope.partner_id}:{scope.session_key}"
    ):
        raise CapabilityPrerequisiteError("A verified private companion session is required.")
    return scope
