"""Load the shipped Auto routing configuration once per process."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
from typing import Any, Mapping

import yaml

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
DEFAULT_CONFIG_PATH = Path(__file__).with_name("routing_config.yaml")
_REQUIRED_RULE_FIELDS = ("id", "capability", "reason")
_V1_SUGGEST_ONLY_WORKSPACES = frozenset({"mastery_path", "immersive_reading"})

_snapshot: RoutingConfiguration | None = None


@dataclass(frozen=True)
class WorkspaceRoutingPolicy:
    workspace_mode: str
    default_capability: str
    auto_route: bool
    allowed: tuple[str, ...]
    suggest_once: tuple[str, ...]


@dataclass(frozen=True)
class RoutingRule:
    id: str
    capability: str
    language: str
    reason: str
    risk: str
    regex: str | None = None
    require_groups: tuple[tuple[str, ...], ...] = ()
    exclude_patterns: tuple[str, ...] = ()
    compiled_regex: re.Pattern[str] | None = field(default=None, compare=False, hash=False)


@dataclass(frozen=True)
class RoutingConfiguration:
    schema_version: int
    workspaces: Mapping[str, WorkspaceRoutingPolicy]
    rules: tuple[RoutingRule, ...]
    paraphrase_examples: Mapping[str, tuple[str, ...]]
    thresholds: Mapping[str, Any]
    loaded_at: str
    load_error: str | None = None

    @property
    def usable(self) -> bool:
        return self.load_error is None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _empty_configuration(error: str) -> RoutingConfiguration:
    logger.error("Auto routing configuration is unusable: %s", error)
    return RoutingConfiguration(
        schema_version=0,
        workspaces={},
        rules=(),
        paraphrase_examples={},
        thresholds={},
        loaded_at=_now(),
        load_error=error,
    )


def _as_str_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    raise ValueError(f"expected a list of strings, got {type(value).__name__}")


def _parse_workspace(raw: Any, fallback_mode: str) -> WorkspaceRoutingPolicy:
    if not isinstance(raw, dict):
        raise ValueError("workspace policy must be a mapping")
    mode = str(raw.get("workspace_mode", fallback_mode) or "")
    default_capability = str(raw.get("default_capability") or "").strip()
    if not default_capability:
        raise ValueError(f"workspace {mode or 'home'} is missing default_capability")
    auto_route = bool(raw.get("auto_route", False))
    # First-release safety: mastery and reading stay suggestion-only even if
    # a later config edit tries to enable silent switching.
    if mode in _V1_SUGGEST_ONLY_WORKSPACES:
        auto_route = False
    return WorkspaceRoutingPolicy(
        workspace_mode=mode,
        default_capability=default_capability,
        auto_route=auto_route,
        allowed=_as_str_tuple(raw.get("allowed")),
        suggest_once=_as_str_tuple(raw.get("suggest_once")),
    )


def _parse_rule(raw: Any) -> RoutingRule:
    if not isinstance(raw, dict):
        raise ValueError("rule must be a mapping")
    missing = [field for field in _REQUIRED_RULE_FIELDS if not str(raw.get(field) or "").strip()]
    if missing:
        raise ValueError(f"rule is missing {', '.join(missing)}")
    regex = raw.get("regex")
    compiled = None
    if regex:
        compiled = re.compile(str(regex), re.IGNORECASE)
    groups_raw = raw.get("require_groups") or ()
    groups: list[tuple[str, ...]] = []
    if groups_raw:
        if not isinstance(groups_raw, (list, tuple)):
            raise ValueError(f"rule {raw.get('id')} require_groups must be a list")
        for group in groups_raw:
            groups.append(_as_str_tuple(group))
    if compiled is None and not groups:
        raise ValueError(f"rule {raw.get('id')} needs regex or require_groups")
    return RoutingRule(
        id=str(raw["id"]).strip(),
        capability=str(raw["capability"]).strip(),
        language=str(raw.get("language") or "").strip(),
        reason=str(raw["reason"]).strip(),
        risk=str(raw.get("risk") or "medium").strip() or "medium",
        regex=str(regex) if regex else None,
        require_groups=tuple(groups),
        exclude_patterns=_as_str_tuple(raw.get("exclude_patterns")),
        compiled_regex=compiled,
    )


def _capability_is_routable(name: str) -> bool:
    try:
        from deeptutor.runtime.bootstrap.builtin_capabilities import BUILTIN_CAPABILITY_SPECS
    except Exception:
        BUILTIN_CAPABILITY_SPECS = {}
    spec = BUILTIN_CAPABILITY_SPECS.get(name)
    if spec is not None:
        return bool(spec.manifest.routable)
    try:
        from deeptutor.runtime.registry.capability_registry import get_capability_registry

        capability = get_capability_registry().get(name)
    except Exception:
        return False
    if capability is None:
        return False
    return bool(getattr(capability.manifest, "routable", False))


def _filter_capabilities(
    names: tuple[str, ...],
    *,
    default_capability: str,
) -> tuple[str, ...]:
    kept: list[str] = []
    for name in names:
        if name == default_capability or _capability_is_routable(name):
            if name not in kept:
                kept.append(name)
            continue
        logger.info("Ignoring unregistered or non-routable capability %s in routing config", name)
    return tuple(kept)


def load_routing_configuration(path: Path | None = None) -> RoutingConfiguration:
    """Parse one configuration file into an immutable snapshot."""
    config_path = path or DEFAULT_CONFIG_PATH
    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _empty_configuration(f"routing configuration not found: {config_path}")
    except OSError as exc:
        return _empty_configuration(f"routing configuration could not be read: {exc}")

    try:
        payload = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        return _empty_configuration(f"routing configuration is damaged: {exc}")

    if not isinstance(payload, dict):
        return _empty_configuration("routing configuration must be a mapping")

    try:
        version = int(payload.get("schema_version"))
    except (TypeError, ValueError):
        return _empty_configuration("routing configuration schema_version is missing or invalid")
    if version != SCHEMA_VERSION:
        return _empty_configuration(f"unrecognized routing configuration schema_version: {version}")

    try:
        workspaces_raw = payload.get("workspaces") or {}
        if not isinstance(workspaces_raw, dict) or not workspaces_raw:
            raise ValueError("workspaces must be a non-empty mapping")
        workspaces = {
            str(key): _parse_workspace(value, "" if key == "home_chat" else str(key))
            for key, value in workspaces_raw.items()
        }
        filtered_workspaces: dict[str, WorkspaceRoutingPolicy] = {}
        for key, policy in workspaces.items():
            filtered_workspaces[key] = WorkspaceRoutingPolicy(
                workspace_mode=policy.workspace_mode,
                default_capability=policy.default_capability,
                auto_route=policy.auto_route,
                allowed=_filter_capabilities(
                    policy.allowed, default_capability=policy.default_capability
                ),
                suggest_once=_filter_capabilities(
                    policy.suggest_once, default_capability=policy.default_capability
                ),
            )

        rules_raw = payload.get("rules") or []
        if not isinstance(rules_raw, list):
            raise ValueError("rules must be a list")
        rules: list[RoutingRule] = []
        for item in rules_raw:
            rule = _parse_rule(item)
            if not _capability_is_routable(rule.capability):
                logger.info(
                    "Ignoring rule %s for unregistered or non-routable capability %s",
                    rule.id,
                    rule.capability,
                )
                continue
            rules.append(rule)

        examples_raw = payload.get("paraphrase_examples") or {}
        if not isinstance(examples_raw, dict):
            raise ValueError("paraphrase_examples must be a mapping")
        examples = {
            str(capability): _as_str_tuple(values)
            for capability, values in examples_raw.items()
            if _capability_is_routable(str(capability))
        }

        thresholds = payload.get("thresholds") or {}
        if not isinstance(thresholds, dict):
            raise ValueError("thresholds must be a mapping")
    except (TypeError, ValueError, re.error) as exc:
        return _empty_configuration(f"routing configuration has unrecognized rules: {exc}")

    return RoutingConfiguration(
        schema_version=version,
        workspaces=filtered_workspaces,
        rules=tuple(rules),
        paraphrase_examples=examples,
        thresholds=thresholds,
        loaded_at=_now(),
        load_error=None,
    )


def get_routing_configuration() -> RoutingConfiguration:
    """Return the process startup snapshot. Later file edits are ignored."""
    global _snapshot
    if _snapshot is None:
        _snapshot = load_routing_configuration()
    return _snapshot


def reset_routing_configuration(snapshot: RoutingConfiguration | None = None) -> None:
    """Replace or clear the cached snapshot. Tests use this to isolate loads."""
    global _snapshot
    _snapshot = snapshot


__all__ = [
    "DEFAULT_CONFIG_PATH",
    "RoutingConfiguration",
    "RoutingRule",
    "SCHEMA_VERSION",
    "WorkspaceRoutingPolicy",
    "get_routing_configuration",
    "load_routing_configuration",
    "reset_routing_configuration",
]
