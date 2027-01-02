"""Serialized context contributed by an optional content application."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class SourceContext:
    text: str = ""
    references: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # Rendered text by source ID, within the same budget as the combined text.
    sections: dict[str, str] = field(default_factory=dict)
