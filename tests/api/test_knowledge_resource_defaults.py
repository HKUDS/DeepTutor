"""Resource-scoped knowledge-base listing resolves each manager's default once."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from deeptutor.api.routers import knowledge as knowledge_router


class _FakeManager:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.default_calls = 0
        self.info_calls: list[tuple[str, bool, str | None]] = []

    def get_default(self) -> str:
        self.default_calls += 1
        return "kb1"

    def get_info(
        self, name: str, *, refresh_config: bool = True, default_name: str | None = None
    ) -> dict:
        if default_name is None:
            default_name = self.get_default()
        self.info_calls.append((name, refresh_config, default_name))
        return {"name": name, "is_default": name == default_name, "statistics": {}}


def test_resource_listing_resolves_default_once_per_manager(monkeypatch) -> None:
    manager = _FakeManager(Path("/tmp/kb-root"))
    resources = {
        "admin:kb:kb1": SimpleNamespace(
            id="admin:kb:kb1", name="kb1", source="admin", assigned=False, read_only=False
        ),
        "admin:kb:kb2": SimpleNamespace(
            id="admin:kb:kb2", name="kb2", source="admin", assigned=False, read_only=False
        ),
    }
    accesses = [
        {"id": resource_id, "name": resource.name, "provenance_label": ""}
        for resource_id, resource in resources.items()
    ]
    monkeypatch.setattr(knowledge_router, "list_visible_kb_access", lambda: accesses)
    monkeypatch.setattr(knowledge_router, "resolve_kb", lambda resource_id: resources[resource_id])
    monkeypatch.setattr(knowledge_router, "manager_for_resource", lambda _resource: manager)

    result = knowledge_router._resource_knowledge_bases()

    assert [item.name for item in result] == ["kb1", "kb2"]
    assert [item.is_default for item in result] == [True, False]
    assert manager.default_calls == 1
    assert manager.info_calls == [
        ("kb1", False, "kb1"),
        ("kb2", False, "kb1"),
    ]
