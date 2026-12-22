"""Compatibility view of module-owned, import-free capability declarations."""

from __future__ import annotations

from dataclasses import dataclass

from deeptutor.core.capability_protocol import CapabilityManifest
from deeptutor.modules.catalog import manifests


@dataclass(frozen=True, slots=True)
class BuiltinCapabilitySpec:
    class_path: str
    manifest: CapabilityManifest
    internal: bool = False


BUILTIN_CAPABILITY_SPECS = {
    name: BuiltinCapabilitySpec(
        spec["class_path"], CapabilityManifest(**spec["manifest"]), spec.get("internal", False)
    )
    for name, spec in sorted(
        (
            (name, spec)
            for module in manifests().values()
            for name, spec in module["capabilities"].items()
        ),
        key=lambda row: row[1]["order"],
    )
}
# 完整注册表允许服务端分派内部能力，兼容视图仅列出用户可选模式。
INTERNAL_CAPABILITIES = frozenset(
    name for name, spec in BUILTIN_CAPABILITY_SPECS.items() if spec.internal
)
BUILTIN_CAPABILITY_CLASSES = {
    name: spec.class_path for name, spec in BUILTIN_CAPABILITY_SPECS.items() if not spec.internal
}


def builtin_capability_manifest(name: str) -> CapabilityManifest:
    from dataclasses import replace

    from deeptutor.runtime.request_contracts import get_capability_request_schema

    return replace(
        BUILTIN_CAPABILITY_SPECS[name].manifest, request_schema=get_capability_request_schema(name)
    )


__all__ = [
    "BUILTIN_CAPABILITY_SPECS",
    "BUILTIN_CAPABILITY_CLASSES",
    "INTERNAL_CAPABILITIES",
    "BuiltinCapabilitySpec",
    "builtin_capability_manifest",
]
