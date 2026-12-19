from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

import pytest

from deeptutor.agents.loop.loop_state import AgentLoopState
from deeptutor.core.context import UnifiedContext, WorkspaceRuntimeContext
from deeptutor.services.path_service import PathService
from deeptutor.services.workspace.linked_presentation import (
    publish_linked_outputs,
    remember_unpresented_outputs,
)


@pytest.fixture
def workspace_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from deeptutor.services.workspace import service as service_module

    paths = PathService(workspace_root=tmp_path / "runtime")
    paths.ensure_all_directories()
    monkeypatch.setattr(service_module, "get_path_service", lambda: paths)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS", raising=False)
    from deeptutor.services.workspace import ContentWorkspaceService

    return ContentWorkspaceService()


def test_remember_keeps_only_unpresented_output_files() -> None:
    pending: set[str] = set()
    answer = "outputs/chat/session/turn/answer.docx"
    remember_unpresented_outputs(
        pending,
        [],
        {
            "exec-1": {
                "artifacts": [
                    {"relative_path": answer},
                    {"relative_path": "notes.md"},
                    {"relative_path": "outputs/../../secret.txt"},
                ]
            }
        },
    )
    assert pending == {answer}

    remember_unpresented_outputs(
        pending,
        [{"type": "workspace_item", "relative_path": answer}],
        {"present-1": {"workspace_items": [{"relative_path": answer}]}},
    )
    assert pending == set()


def test_answer_link_publishes_the_file_the_turn_wrote(workspace_service) -> None:
    service = workspace_service
    binding = service.current_binding(ensure_output=True)
    answer = "outputs/chat/unified_1/turn_1/高中语文每日一练参考答案.docx"
    sibling = "outputs/chat/unified_1/turn_1/draft.txt"
    for relative, payload in ((answer, b"answer"), (sibling, b"draft")):
        path = binding.root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

    state = AgentLoopState()
    state.unpresented_outputs.update({answer, sibling})
    context = UnifiedContext()
    context.runtime.workspace = WorkspaceRuntimeContext(
        workspace_id=binding.workspace_id,
        root=str(binding.root),
    )
    encoded = quote(answer, safe="/")
    publish_linked_outputs(
        context,
        state,
        (
            "参考答案在这里：[下载](/chat/"
            + encoded
            + ")\n\n```\noutputs/chat/unified_1/turn_1/draft.txt\n```"
        ),
    )

    assert [item["relative_path"] for item in state.sources] == [answer]
    assert state.sources[0]["type"] == "workspace_item"
    assert state.sources[0]["url"].startswith("/files/workspace-items/")
    assert answer not in state.unpresented_outputs
    assert sibling in state.unpresented_outputs
    published, _item = service.resolve_published_item(
        state.sources[0]["workspace_id"], state.sources[0]["workspace_item_id"]
    )
    assert published.read_bytes() == b"answer"


def test_plain_path_mention_is_presented_and_unlinked_files_are_not(workspace_service) -> None:
    service = workspace_service
    binding = service.current_binding(ensure_output=True)
    named = "outputs/chat/session/turn/sheet.xlsx"
    extra = "outputs/chat/session/turn/scratch.bin"
    for relative in (named, extra):
        path = binding.root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    state = AgentLoopState()
    state.unpresented_outputs.update({named, extra})
    context = UnifiedContext()
    context.runtime.workspace = WorkspaceRuntimeContext(
        workspace_id=binding.workspace_id, root=str(binding.root)
    )

    publish_linked_outputs(context, state, f"文件已写到 {named}")

    assert [item["relative_path"] for item in state.sources] == [named]


def test_backup_link_does_not_also_publish_the_shorter_file(workspace_service) -> None:
    service = workspace_service
    binding = service.current_binding(ensure_output=True)
    original = "outputs/chat/session/turn/report.docx"
    backup = "outputs/chat/session/turn/report.docx.bak"
    for relative in (original, backup):
        path = binding.root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    state = AgentLoopState()
    state.unpresented_outputs.update({original, backup})
    context = UnifiedContext()
    context.runtime.workspace = WorkspaceRuntimeContext(
        workspace_id=binding.workspace_id, root=str(binding.root)
    )

    publish_linked_outputs(context, state, f"备份见 [下载](/chat/{backup})")

    assert [item["relative_path"] for item in state.sources] == [backup]


def test_chinese_filename_boundary_keeps_the_shorter_name_unpublished(workspace_service) -> None:
    service = workspace_service
    binding = service.current_binding(ensure_output=True)
    short = "outputs/chat/session/turn/报告.docx"
    longer = "outputs/chat/session/turn/报告.docx副本"
    for relative in (short, longer):
        path = binding.root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    def publish(text: str) -> list[str]:
        state = AgentLoopState()
        state.unpresented_outputs.update({short, longer})
        context = UnifiedContext()
        context.runtime.workspace = WorkspaceRuntimeContext(
            workspace_id=binding.workspace_id, root=str(binding.root)
        )
        publish_linked_outputs(context, state, text)
        return [item["relative_path"] for item in state.sources]

    assert publish(f"备份见 [下载](/chat/{longer})") == [longer]
    assert publish(f"见 {short}。") == [short]


def test_sentence_period_ends_the_name_and_a_backup_suffix_does_not(workspace_service) -> None:
    service = workspace_service
    binding = service.current_binding(ensure_output=True)
    original = "outputs/chat/session/turn/report.docx"
    backup = "outputs/chat/session/turn/report.docx.bak"
    for relative in (original, backup):
        path = binding.root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    def publish(text: str) -> list[str]:
        state = AgentLoopState()
        state.unpresented_outputs.update({original, backup})
        context = UnifiedContext()
        context.runtime.workspace = WorkspaceRuntimeContext(
            workspace_id=binding.workspace_id, root=str(binding.root)
        )
        publish_linked_outputs(context, state, text)
        return [item["relative_path"] for item in state.sources]

    assert publish(f"See {original}.") == [original]
    assert publish(f"See {original}. The copy is elsewhere.") == [original]
    assert publish(f"See {backup}") == [backup]


def test_publish_skips_a_turn_without_a_workspace() -> None:
    state = AgentLoopState()
    state.unpresented_outputs.add("outputs/chat/session/turn/answer.docx")

    publish_linked_outputs(
        UnifiedContext(),
        state,
        "见 [答案](outputs/chat/session/turn/answer.docx)",
    )

    assert state.sources == []
    assert state.unpresented_outputs == {"outputs/chat/session/turn/answer.docx"}
