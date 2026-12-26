"""Workspace policy and candidate-set construction for Auto routing."""

from __future__ import annotations

from dataclasses import dataclass

from deeptutor.runtime.capability_routing.config_loader import (
    RoutingConfiguration,
    WorkspaceRoutingPolicy,
    get_routing_configuration,
)
from deeptutor.runtime.capability_routing.mode_preferences import mode_enabled
from deeptutor.runtime.capability_routing.signals import RoutingSignals

_HOME_POLICY = WorkspaceRoutingPolicy(
    workspace_mode="",
    default_capability="chat",
    auto_route=True,
    allowed=("chat",),
    suggest_once=(),
)


@dataclass(frozen=True)
class CandidateSet:
    default_capability: str
    allowed: tuple[str, ...]
    suggest_once: tuple[str, ...]
    auto_route: bool


def workspace_policy_for(
    workspace_mode: str,
    configuration: RoutingConfiguration | None = None,
) -> WorkspaceRoutingPolicy:
    config = configuration or get_routing_configuration()
    mode = str(workspace_mode or "").strip()
    if not config.usable:
        if mode == "mastery_path":
            return WorkspaceRoutingPolicy("mastery_path", "mastery_path", False, ("mastery_path",), ())
        if mode == "immersive_reading":
            return WorkspaceRoutingPolicy(
                "immersive_reading", "immersive_reading", False, ("immersive_reading", "chat"), ()
            )
        return _HOME_POLICY
    if not mode:
        return config.workspaces.get("home_chat") or next(iter(config.workspaces.values()), _HOME_POLICY)
    for policy in config.workspaces.values():
        if policy.workspace_mode == mode:
            return policy
    return WorkspaceRoutingPolicy(mode, mode, False, (mode,), ())


def _capability_routable(name: str) -> bool:
    try:
        from deeptutor.runtime.bootstrap.builtin_capabilities import BUILTIN_CAPABILITY_SPECS
    except Exception:
        return name == "chat"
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


def _capability_available(name: str, signals: RoutingSignals) -> bool:
    if signals.available_capabilities is not None:
        return name in signals.available_capabilities
    if name in {"chat", "mastery_path", "immersive_reading"}:
        return True
    try:
        from deeptutor.modules.catalog import contribution_enabled

        return bool(contribution_enabled("capabilities", name))
    except Exception:
        return True


def _capability_granted(name: str, signals: RoutingSignals) -> bool:
    if signals.granted_capabilities is not None:
        return name in signals.granted_capabilities
    try:
        from deeptutor.multi_user.learning_access import current_learning_policy

        policy = current_learning_policy()
    except Exception:
        return True
    if not policy:
        return True
    allowed = set(policy.get("allowed_capabilities") or [])
    return name in allowed


def _eligible(name: str, signals: RoutingSignals, *, require_routable: bool) -> bool:
    if require_routable and not _capability_routable(name) and name not in {
        "mastery_path",
        "immersive_reading",
    }:
        return False
    return _capability_available(name, signals) and _capability_granted(name, signals)


def build_candidate_set(
    signals: RoutingSignals,
    configuration: RoutingConfiguration | None = None,
) -> CandidateSet:
    policy = workspace_policy_for(signals.workspace_mode, configuration)
    default = policy.default_capability
    allowed = tuple(
        name
        for name in policy.allowed
        if name == default
        or (
            _eligible(name, signals, require_routable=True)
            and mode_enabled(name, signals.mode_preferences)
        )
    )
    if default not in allowed:
        allowed = (default, *allowed)
    suggest_once = tuple(
        name for name in policy.suggest_once if _eligible(name, signals, require_routable=True)
    )
    auto_route = bool(signals.effective_auto_route and policy.auto_route)
    return CandidateSet(
        default_capability=default,
        allowed=allowed,
        suggest_once=suggest_once,
        auto_route=auto_route,
    )
