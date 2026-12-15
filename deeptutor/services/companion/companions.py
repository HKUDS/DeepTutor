"""Who a companion is, as far as scheduling cares: owner, cap and timezone.

A companion is a partner with ``PartnerConfig.is_companion`` (module C's
field); its ``owner_id`` is the user it belongs to and ``disturbance_cap``
is the daily proactive cap (决议 D3/D4). The timezone is B's own setting.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
import os
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)

DEFAULT_DISTURBANCE_CAP = 5


@dataclass(frozen=True)
class CompanionInfo:
    companion_id: str
    user_id: str
    daily_cap: int = DEFAULT_DISTURBANCE_CAP


class CompanionDirectory(Protocol):
    def get(self, companion_id: str) -> CompanionInfo | None: ...

    def for_user(self, user_id: str) -> CompanionInfo | None: ...


class PartnerCompanionDirectory:
    """Reads companions from the partner manager (module C's config fields)."""

    def _manager(self):
        from deeptutor.services.partners.manager import get_partner_manager

        return get_partner_manager()

    def _info(self, partner_id: str, config) -> CompanionInfo:
        cap = getattr(config, "disturbance_cap", DEFAULT_DISTURBANCE_CAP)
        try:
            cap = max(1, min(50, int(cap)))
        except (TypeError, ValueError):
            cap = DEFAULT_DISTURBANCE_CAP
        return CompanionInfo(
            companion_id=partner_id,
            user_id=str(getattr(config, "owner_id", "") or ""),
            daily_cap=cap,
        )

    def get(self, companion_id: str) -> CompanionInfo | None:
        try:
            config = self._manager().load_config(companion_id)
        except Exception:  # noqa: BLE001
            logger.debug("companion: cannot load partner %s", companion_id, exc_info=True)
            return None
        if config is None or not getattr(config, "is_companion", False):
            return None
        from deeptutor.services.partners.interaction import actor_for_account

        info = self._info(companion_id, config)
        if not info.user_id or actor_for_account(info.user_id) is None:
            return None
        return info

    def for_user(self, user_id: str) -> CompanionInfo | None:
        try:
            manager = self._manager()
            partner_ids = [str(item.get("partner_id") or "") for item in manager.list_partners()]
        except Exception:  # noqa: BLE001
            logger.debug("companion: cannot list partners", exc_info=True)
            return None
        for partner_id in sorted(filter(None, partner_ids)):
            config = manager.load_config(partner_id)
            if config is None or not getattr(config, "is_companion", False):
                continue
            if str(getattr(config, "owner_id", "") or "") == user_id:
                return self._info(partner_id, config)
        return None


class StaticCompanionDirectory:
    """Tests and scripts: a fixed set of companions."""

    def __init__(self, companions: list[CompanionInfo]) -> None:
        self._by_id = {item.companion_id: item for item in companions}

    def get(self, companion_id: str) -> CompanionInfo | None:
        return self._by_id.get(companion_id)

    def for_user(self, user_id: str) -> CompanionInfo | None:
        for item in self._by_id.values():
            if item.user_id == user_id:
                return item
        return None


def server_timezone() -> str:
    """Best-effort IANA name of the server's zone; ``UTC`` when unknown."""
    name = os.environ.get("TZ", "").strip()
    if name and "/" in name:
        return name
    try:
        target = Path("/etc/localtime").resolve()
        parts = target.parts
        if "zoneinfo" in parts:
            return "/".join(parts[parts.index("zoneinfo") + 1 :])
    except OSError:
        pass
    key = getattr(datetime.now().astimezone().tzinfo, "key", "")
    return key or "UTC"


__all__ = [
    "DEFAULT_DISTURBANCE_CAP",
    "CompanionDirectory",
    "CompanionInfo",
    "PartnerCompanionDirectory",
    "StaticCompanionDirectory",
    "server_timezone",
]
