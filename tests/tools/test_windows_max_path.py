"""Regression tests for Windows MAX_PATH (260) handling in exec and workspace_present (#4026)."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.services.path_service import PathService
from deeptutor.services.sandbox.spec import ExecResult
from deeptutor.services.workspace import service as workspace_service_module
from deeptutor.services.workspace.context import workspace_context
from deeptutor.services.workspace.service import (
    ContentWorkspaceService,
    _fs_path,
    _strip_win_extended_prefix,
)
from deeptutor.tools import exec_tool as exec_tool_module
from deeptutor.tools.exec_tool import ExecTool


def _staged_main_from_command(command: str) -> Path:
    """Map the Windows-style `python <path>` argument back onto the host filesystem."""
    raw = command.removeprefix("python ").strip("'")
    return Path(raw.replace("\\", os.sep))


@pytest.mark.asyncio
async def test_exec_tool_stages_deep_windows_call_dir_in_short_temp_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When call_dir >= 200 chars on win32, source files stage under %TEMP% (< 260 chars)."""
    deep_root = tmp_path / ("workspace_" + "a" * 85) / ("turn_" + "b" * 95)
    code_workdir = deep_root / "exec"
    source_dir = deep_root / ".deeptutor" / "execution" / "exec_calls"
    assert len(str(source_dir / "python_0123456789ab" / "deeptutor_pptx_fonts.py")) > 260

    observed: dict[str, Any] = {}

    class FakeLocalWindowsSandbox:
        settings = SimpleNamespace(runner_url="")

        async def run(self, request: Any, *, user_id: str) -> ExecResult:
            # Verify staged files exist during execution and stay well below MAX_PATH (260).
            observed["workdir"] = request.workdir
            observed["command"] = request.command
            staged_main = _staged_main_from_command(request.command)
            observed["staged_dir"] = staged_main.parent
            assert len(str(staged_main)) < 260
            assert len(str(staged_main.parent / "deeptutor_pptx_fonts.py")) < 260
            assert staged_main.is_file()
            assert (staged_main.parent / "deeptutor_pptx_fonts.py").is_file()
            # Simulate writing a relative output artifact in workdir and echoing staged path.
            (Path(request.workdir) / "chart.txt").write_text("ok", encoding="utf-8")
            return ExecResult(
                stdout=f"ran from {staged_main}\n",
                stderr="",
                exit_code=0,
            )

    import deeptutor.services.sandbox as sandbox_pkg
    import deeptutor.services.sandbox.artifacts as sandbox_artifacts

    path_service = PathService(workspace_root=deep_root)
    monkeypatch.setattr(exec_tool_module.sys, "platform", "win32")
    monkeypatch.setattr(sandbox_pkg, "get_sandbox_service", lambda: FakeLocalWindowsSandbox())
    monkeypatch.setattr(sandbox_artifacts, "get_path_service", lambda: path_service)

    result = await ExecTool().execute(
        code="print('ok')",
        _sandbox_code_workdir=str(code_workdir),
        _sandbox_source_dir=str(source_dir),
        _workspace_root=str(deep_root),
        _sandbox_internal_root=str(deep_root / ".deeptutor" / "execution"),
    )

    assert result.success is True
    assert observed["workdir"] == str(code_workdir)
    assert (code_workdir / "chart.txt").is_file()
    staged_dir: Path = observed["staged_dir"]
    assert staged_dir.name.startswith("dt_exec_")
    # Temporary staging directory must be cleaned up and redacted from rendered output.
    assert not staged_dir.exists()
    assert str(staged_dir) not in result.content
    assert str(staged_dir) not in str(result.metadata.get("command", ""))


@pytest.mark.asyncio
async def test_exec_tool_keeps_in_workspace_staging_for_remote_sidecar_on_win32(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A remote runner sidecar only sees mounted workspace directories, never host %TEMP%."""
    deep_root = tmp_path / ("workspace_" + "a" * 85) / ("turn_" + "b" * 95)
    code_workdir = deep_root / "exec"
    source_dir = deep_root / ".deeptutor" / "execution" / "exec_calls"
    captured: dict[str, Any] = {}

    class FakeSidecarSandbox:
        settings = SimpleNamespace(runner_url="http://127.0.0.1:9000")

        async def run(self, request: Any, *, user_id: str) -> ExecResult:
            captured["command"] = request.command
            return ExecResult(stdout="ok\n", exit_code=0)

    import deeptutor.services.sandbox as sandbox_pkg
    import deeptutor.services.sandbox.artifacts as sandbox_artifacts

    path_service = PathService(workspace_root=deep_root)
    monkeypatch.setattr(exec_tool_module.sys, "platform", "win32")
    monkeypatch.setattr(sandbox_pkg, "get_sandbox_service", lambda: FakeSidecarSandbox())
    monkeypatch.setattr(sandbox_artifacts, "get_path_service", lambda: path_service)

    result = await ExecTool().execute(
        code="print('ok')",
        _sandbox_code_workdir=str(code_workdir),
        _sandbox_source_dir=str(source_dir),
    )

    assert result.success is True
    staged_main = _staged_main_from_command(captured["command"])
    assert staged_main.parent.parent == source_dir.resolve()


@pytest.mark.skipif(sys.platform != "win32", reason="Real Windows subprocess execution check")
@pytest.mark.asyncio
async def test_exec_tool_runs_real_windows_python_subprocess_from_deep_workdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.sandbox.backends import RestrictedSubprocessBackend

    path_service = PathService(workspace_root=tmp_path / "桌面数据")
    base_turn = path_service.get_task_workspace("chat", "t")
    pad = max(10, 225 - len(str(base_turn)))
    turn_dir = path_service.get_task_workspace("chat", "t_" + "a" * pad)
    code_workdir = turn_dir / "exec"
    source_dir = turn_dir / ".deeptutor" / "execution" / "exec_calls"
    assert len(str(code_workdir)) < 250
    assert len(str(source_dir / "python_0123456789ab" / "deeptutor_pptx_fonts.py")) > 260

    backend = RestrictedSubprocessBackend()

    class DirectWindowsSandbox:
        settings = SimpleNamespace(runner_url="")

        async def run(self, request: Any, *, user_id: str) -> ExecResult:
            return await backend.exec(request)

    import deeptutor.services.sandbox as sandbox_pkg
    import deeptutor.services.sandbox.artifacts as sandbox_artifacts

    monkeypatch.setattr(sandbox_pkg, "get_sandbox_service", lambda: DirectWindowsSandbox())
    monkeypatch.setattr(sandbox_artifacts, "get_path_service", lambda: path_service)

    result = await ExecTool().execute(
        code=(
            "from pathlib import Path\n"
            "import sys\n"
            "import deeptutor_pptx_fonts\n"
            "msg = sys.stdin.read().strip()\n"
            "Path('figure.txt').write_text(msg, encoding='utf-8')\n"
            "print('done:' + msg)\n"
        ),
        stdin="hello-max-path",
        _sandbox_code_workdir=str(code_workdir),
        _sandbox_source_dir=str(source_dir),
    )

    assert result.success is True
    assert "done:hello-max-path" in result.content
    assert (code_workdir / "figure.txt").read_text(encoding="utf-8") == "hello-max-path"
    assert [row["filename"] for row in result.metadata["artifacts"]] == ["figure.txt"]


def test_win_extended_path_helpers_round_trip_drive_and_unc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(workspace_service_module, "_IS_WINDOWS", True)
    monkeypatch.setattr(workspace_service_module.os.path, "abspath", lambda p: str(p))
    short = Path(r"C:\Users\alice\notes.md")
    assert _fs_path(short) == short

    long_drive = "C:\\" + ("segment_" * 32) + "\\blob"
    prefixed = _fs_path(Path(long_drive))
    assert str(prefixed).startswith("\\\\?\\")
    assert str(_strip_win_extended_prefix(prefixed)) == long_drive

    long_unc = "\\\\fileserver\\share\\" + ("folder_" * 35) + "\\blob"
    unc_prefixed = _fs_path(Path(long_unc))
    assert str(unc_prefixed).startswith("\\\\?\\UNC\\fileserver\\share\\")
    assert str(_strip_win_extended_prefix(unc_prefixed)) == long_unc


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length filesystem syscalls")
def test_workspace_present_handles_over_260_char_paths_under_strict_max_path_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulate default Windows 11 (LongPathsEnabled=0) where unprefixed >=260 paths raise WinError 3."""
    deep_home = tmp_path / ("桌面学习工作区_" + "d" * 60)
    paths = PathService(workspace_root=deep_home / "data")
    monkeypatch.setattr(workspace_service_module, "get_path_service", lambda: paths)
    monkeypatch.setattr("deeptutor.services.path_service.get_path_service", lambda: paths)
    monkeypatch.setattr("deeptutor.multi_user.paths.get_account_path_service", lambda: paths)

    service = ContentWorkspaceService()
    created = service.create_workspace("Partner Deep Workspace")
    binding = service.binding_by_id(created["workspace_id"])
    output_file = binding.root / "outputs" / "generated_plot.png"
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(b"\x89PNG\r\n\x1a\npayload")

    real_replace = os.replace
    real_mkstemp = tempfile.mkstemp

    def _assert_win32_safe(raw_path: Any) -> None:
        text = os.fspath(raw_path)
        if isinstance(text, bytes):
            text = text.decode("utf-8", errors="replace")
        if len(text) >= 260 and not text.startswith("\\\\?\\"):
            raise FileNotFoundError(2, "The system cannot find the path specified", text, 3)

    def _guarded_replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        _assert_win32_safe(src)
        _assert_win32_safe(dst)
        real_replace(src, dst, *args, **kwargs)

    def _guarded_mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
        if "dir" in kwargs and kwargs["dir"] is not None:
            _assert_win32_safe(kwargs["dir"])
        return real_mkstemp(*args, **kwargs)

    def _guarded_is_file(self: Path) -> bool:
        text = str(self)
        if len(text) >= 260 and not text.startswith("\\\\?\\"):
            raise FileNotFoundError(2, "The system cannot find the path specified", text, 3)
        return real_is_file(self)

    real_is_file = Path.is_file
    monkeypatch.setattr(workspace_service_module.os, "replace", _guarded_replace)
    monkeypatch.setattr(workspace_service_module.tempfile, "mkstemp", _guarded_mkstemp)
    monkeypatch.setattr(Path, "is_file", _guarded_is_file)

    with workspace_context(binding.workspace_id):
        expected_unprefixed = (
            binding.root
            / ".deeptutor"
            / "data"
            / "user"
            / "workspace"
            / "workspace_presentations"
            / binding.workspace_id
            / "blobs"
            / ("0" * 64)
        )
        assert len(str(expected_unprefixed)) > 260

        published = service.publish(
            binding, [{"path": "outputs/generated_plot.png", "title": "Plot"}]
        )
        assert len(published) == 1
        blob_path, loaded = service.resolve_published_item(
            binding.workspace_id, published[0].workspace_item_id
        )
        assert str(blob_path).startswith("\\\\?\\")
        assert blob_path.read_bytes() == b"\x89PNG\r\n\x1a\npayload"
        assert loaded.filename == "generated_plot.png"
