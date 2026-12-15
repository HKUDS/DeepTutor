"""学伴消息发布与额度查询。"""

from __future__ import annotations

import importlib
import logging
import threading
from typing import Any

from deeptutor.services.companion.contracts import (
    CompanionDelivery,
    DeliveryResult,
)

logger = logging.getLogger(__name__)

_C_MODULE = "deeptutor.services.partners.companion_delivery"

_lock = threading.Lock()
_delivery: CompanionDelivery | None = None


class PartnerDeliveryAdapter:
    """Calls module C's ``companion_delivery`` functions.

    ``already_persisted`` is ``False``: A only returns text (决议 D7), so C is
    the one that writes the message into ``companion:main``.
    """

    def __init__(self, module_name: str = _C_MODULE, *, scheduler=None) -> None:
        self._scheduler = scheduler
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
        event=None,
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
                expected_owner=user_id,
                scheduler=self._scheduler,
                event=event,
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
            return int(
                reader(
                    companion_id, actor=None, timezone_name=timezone_name, scheduler=self._scheduler
                )
            )
        except Exception:  # noqa: BLE001
            logger.debug("companion: proactive count unavailable", exc_info=True)
            return None


def _to_delivery_result(result: Any) -> DeliveryResult:
    if isinstance(result, DeliveryResult):
        return result
    data = result.to_dict() if hasattr(result, "to_dict") else dict(vars(result))
    fields = DeliveryResult.__dataclass_fields__
    return DeliveryResult(**{key: value for key, value in data.items() if key in fields})


def get_delivery(*, scheduler=None) -> CompanionDelivery:
    with _lock:
        return _delivery or PartnerDeliveryAdapter(scheduler=scheduler)


def register_delivery(delivery: CompanionDelivery) -> None:
    global _delivery
    with _lock:
        _delivery = delivery


def reset_providers() -> None:
    """Tests only."""
    global _delivery
    with _lock:
        _delivery = None
