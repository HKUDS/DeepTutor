"""Where B finds modules A and C at run time.

A and C register their real implementations with :func:`register_brain` /
:func:`register_delivery`. Until they do, B uses:

* :class:`TemplateBrain` — no LLM; turns the agreement into a plain sentence,
  so the pipeline works end to end before A lands.
* :class:`PartnerDeliveryAdapter` — module C's ``companion_delivery`` when it
  is installed; otherwise every delivery fails with ``delivery_unavailable``.
"""

from __future__ import annotations

import importlib
import logging
import threading
from typing import Any

from deeptutor.services.companion.contracts import (
    CompanionBrain,
    CompanionDelivery,
    DeliveryResult,
    Trigger,
    TurnResult,
)

logger = logging.getLogger(__name__)

_C_MODULE = "deeptutor.services.partners.companion_delivery"

_lock = threading.Lock()
_brain: CompanionBrain | None = None
_delivery: CompanionDelivery | None = None


class TemplateBrain:
    """Fallback brain: no model call, one fixed sentence per trigger type."""

    _TEMPLATES = {
        "reminder": "⏰ 到点啦：{prompt}",
        "daily_question": "📘 今天的一题时间到了：{prompt}",
        "weekly_summary": "📊 该做本周学习小结了：{prompt}",
        "custom": "{prompt}",
    }

    async def run_turn(self, companion_id: str, trigger: Trigger) -> TurnResult:  # noqa: ARG002
        template = self._TEMPLATES.get(trigger.trigger_type, "{prompt}")
        text = template.format(prompt=trigger.prompt.strip())
        if trigger.is_late:
            text += "（晚了一点，刚才没能准时提醒你）"
        return TurnResult(content=text)


class PartnerDeliveryAdapter:
    """Calls module C's ``companion_delivery`` functions.

    ``already_persisted`` is ``False``: A only returns text (决议 D7), so C is
    the one that writes the message into ``companion:main``.
    """

    def __init__(self, module_name: str = _C_MODULE) -> None:
        self._module_name = module_name

    def _module(self) -> Any | None:
        try:
            return importlib.import_module(self._module_name)
        except ImportError:
            return None

    async def deliver(
        self,
        companion_id: str,
        content: str,
        *,
        message_id: str,
        user_id: str,  # noqa: ARG002 - C resolves the owner itself (see below)
        trigger_type: str,
        timezone_name: str | None = None,
    ) -> DeliveryResult:
        module = self._module()
        if module is None:
            return DeliveryResult(
                ok=False,
                status="failed_fallback_web",
                message_id=message_id,
                error_code="delivery_unavailable",
                error_message=f"{self._module_name} is not installed",
            )
        try:
            # ``actor=None``: an agreement belongs to the companion's owner, and
            # C resolves the owner the same way the owner's Web session does
            # (an admin owner maps to the partner-level scope). Passing the
            # raw ``user_id`` string would be taken as an already-resolved key
            # and land the unread badge where the Web never reads it.
            result = await module.deliver_proactive_message(
                companion_id,
                content,
                actor=None,
                trigger_type=trigger_type,
                timezone_name=timezone_name,
                message_id=message_id,
                already_persisted=False,
            )
        except Exception as exc:  # noqa: BLE001 - C promises not to raise; be safe anyway
            logger.exception("companion delivery crashed for %s", companion_id)
            return DeliveryResult(
                ok=False,
                status="failed_fallback_web",
                message_id=message_id,
                error_code="delivery_crashed",
                error_message=f"{type(exc).__name__}: {exc}",
            )
        return _to_delivery_result(result)

    def get_proactive_count_today(
        self,
        companion_id: str,
        *,
        user_id: str,  # noqa: ARG002 - same owner resolution as ``deliver``
        timezone_name: str | None = None,
    ) -> int | None:
        module = self._module()
        reader = getattr(module, "get_proactive_count_today", None) if module else None
        if reader is None:
            return None
        try:
            return int(reader(companion_id, actor=None, timezone_name=timezone_name))
        except Exception:  # noqa: BLE001
            logger.debug("companion: proactive count unavailable", exc_info=True)
            return None


def _to_delivery_result(result: Any) -> DeliveryResult:
    if isinstance(result, DeliveryResult):
        return result
    data = result.to_dict() if hasattr(result, "to_dict") else dict(vars(result))
    fields = DeliveryResult.__dataclass_fields__
    return DeliveryResult(**{key: value for key, value in data.items() if key in fields})


def get_brain() -> CompanionBrain:
    global _brain
    with _lock:
        if _brain is None:
            _brain = TemplateBrain()
        return _brain


def get_delivery() -> CompanionDelivery:
    global _delivery
    with _lock:
        if _delivery is None:
            _delivery = PartnerDeliveryAdapter()
        return _delivery


def register_brain(brain: CompanionBrain) -> None:
    """Module A calls this once its ``CompanionBrain`` is ready."""
    global _brain
    with _lock:
        _brain = brain


def register_delivery(delivery: CompanionDelivery) -> None:
    global _delivery
    with _lock:
        _delivery = delivery


def reset_providers() -> None:
    """Tests only."""
    global _brain, _delivery
    with _lock:
        _brain = None
        _delivery = None


__all__ = [
    "PartnerDeliveryAdapter",
    "TemplateBrain",
    "get_brain",
    "get_delivery",
    "register_brain",
    "register_delivery",
    "reset_providers",
]
