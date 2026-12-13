"""
Capability Protocol
===================

Base class for the Capability layer (Level 2).
Capabilities are multi-step agent pipelines invoked when the user selects
a deep mode (e.g. Deep Solve, Deep Question).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from .context import UnifiedContext
from .stream import StreamEvent

# Allowed values for the optional, purely-informational manifest fields below.
# A control plane (e.g. the cognition router) reads these to tell a cheap,
# interactive capability apart from a deep, expensive one without hard-coding
# capability names.
COGNITIVE_CLASSES: frozenset[str] = frozenset({"primary", "fast", "deep"})
EFFORT_HINTS: frozenset[str] = frozenset({"low", "medium", "high"})


class CapabilityPrerequisiteError(ValueError):
    """A required capability precondition failed; never bypass it by forced finish."""


class StreamBusProtocol(Protocol):
    """Minimal output port required by a turn capability."""

    async def emit(self, event: StreamEvent) -> None: ...

    def stage(self, name: str, *, source: str = "") -> AbstractAsyncContextManager[None]: ...


@dataclass
class CapabilityManifest:
    """Static metadata for a capability."""

    name: str
    description: str
    stages: list[str] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    cli_aliases: list[str] = field(default_factory=list)
    request_schema: dict[str, Any] = field(default_factory=dict)
    config_defaults: dict[str, Any] = field(default_factory=dict)
    # Optional, purely-informational self-description. A router or other
    # control plane can read these to decide whether a capability is cheap and
    # interactive or deep and expensive *without* hard-coding capability
    # names. Defaults keep every existing manifest valid and semantically
    # unchanged; callers that do not understand cognition simply ignore them.
    cognitive_class: Literal["primary", "fast", "deep"] = "primary"
    effort_hint: Literal["low", "medium", "high"] = "medium"

    def __post_init__(self) -> None:
        if self.cognitive_class not in COGNITIVE_CLASSES:
            raise ValueError(
                f"Invalid cognitive_class {self.cognitive_class!r} for capability "
                f"{self.name!r}; expected one of {sorted(COGNITIVE_CLASSES)}"
            )
        if self.effort_hint not in EFFORT_HINTS:
            raise ValueError(
                f"Invalid effort_hint {self.effort_hint!r} for capability "
                f"{self.name!r}; expected one of {sorted(EFFORT_HINTS)}"
            )


class TurnCapability(ABC):
    """
    Abstract base for all capabilities (deep modes).

    Subclasses must provide ``manifest`` and implement ``run``.

    Example::

        class MySolverCapability(TurnCapability):
            manifest = CapabilityManifest(
                name="deep_solve",
                description="Multi-agent problem solving.",
                stages=["planning", "reasoning", "writing"],
                tools_used=["rag", "web_search", "exec"],
            )

            async def run(self, context, stream):
                async with stream.stage("planning", source=self.manifest.name):
                    plan = await self._plan(context)
                ...
    """

    manifest: CapabilityManifest

    @abstractmethod
    async def run(self, context: UnifiedContext, stream: StreamBusProtocol) -> None:
        """Execute the full capability pipeline, emitting events to *stream*."""
        ...

    @property
    def name(self) -> str:
        return self.manifest.name

    @property
    def stages(self) -> list[str]:
        return self.manifest.stages


def __getattr__(name: str):
    if name == "BaseCapability":
        import warnings

        warnings.warn(
            "BaseCapability is deprecated; use TurnCapability. It will be removed in v3.",
            DeprecationWarning,
            stacklevel=2,
        )
        return TurnCapability
    raise AttributeError(name)


__all__ = [
    "CapabilityPrerequisiteError",
    "CapabilityManifest",
    "COGNITIVE_CLASSES",
    "EFFORT_HINTS",
    "StreamBusProtocol",
    "TurnCapability",
]
