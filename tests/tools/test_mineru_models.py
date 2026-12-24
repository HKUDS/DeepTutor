from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from deeptutor.services.parsing.engines.mineru import models as mineru_models
from deeptutor.services.parsing.engines.mineru.models import (
    ModelDownloadManager,
    model_env_overrides,
    render_env_overrides,
    resolve_models_downloader,
)

# ---------------------------------------------------------------------------
# Downloader resolution
# ---------------------------------------------------------------------------


def test_resolver_prefers_configured_cli_sibling(tmp_path: Path) -> None:
    bin_dir = tmp_path / "env" / "bin"
    bin_dir.mkdir(parents=True)
    cli = bin_dir / "mineru"
    cli.write_text("#!/bin/sh\n", encoding="utf-8")
    cli.chmod(0o755)
    downloader = bin_dir / "mineru-models-download"
    downloader.write_text("#!/bin/sh\n", encoding="utf-8")
    downloader.chmod(0o755)

    resolved = resolve_models_downloader(str(cli))
    assert resolved == {"found": True, "path": str(downloader)}


def test_resolver_reports_missing_sibling_no_path_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Even if PATH has the downloader, a configured CLI without a sibling
    # downloader is a miss — the configured env is authoritative.
    monkeypatch.setattr(
        mineru_models.shutil, "which", lambda cmd: "/usr/bin/mineru-models-download"
    )
    cli = tmp_path / "mineru"
    cli.write_text("#!/bin/sh\n", encoding="utf-8")
    cli.chmod(0o755)

    resolved = resolve_models_downloader(str(cli))
    assert resolved["found"] is False
    assert Path(resolved["path"]).name == "mineru-models-download"


@pytest.mark.parametrize("primary_exists", [False, True])
def test_resolver_falls_back_to_exe_launcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, primary_exists: bool
) -> None:
    cli = tmp_path / "mineru.exe"
    cli.touch()
    if primary_exists:
        (tmp_path / "mineru-models-download").touch()
    downloader = tmp_path / "mineru-models-download.exe"
    downloader.touch()
    downloader.chmod(0o755)
    real_access = mineru_models.os.access
    monkeypatch.setattr(
        mineru_models.os,
        "access",
        lambda path, mode: Path(path).name != "mineru-models-download" and real_access(path, mode),
    )
    monkeypatch.setattr(mineru_models.shutil, "which", lambda cmd: pytest.fail("PATH fallback"))

    resolved = resolve_models_downloader(str(cli))
    assert resolved == {"found": True, "path": str(downloader)}


def test_resolver_prefers_exact_name_over_exe_launcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mineru_models.shutil, "which", lambda cmd: pytest.fail("PATH fallback"))
    for name in ("mineru-models-download", "mineru-models-download.exe"):
        sibling = tmp_path / name
        sibling.touch()
        sibling.chmod(0o755)

    assert resolve_models_downloader(str(tmp_path / "mineru.exe")) == {
        "found": True,
        "path": str(tmp_path / "mineru-models-download"),
    }


def test_resolver_falls_back_to_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        mineru_models.shutil, "which", lambda cmd: "/opt/bin/mineru-models-download"
    )
    assert resolve_models_downloader("") == {
        "found": True,
        "path": "/opt/bin/mineru-models-download",
    }

    monkeypatch.setattr(mineru_models.shutil, "which", lambda cmd: None)
    assert resolve_models_downloader("")["found"] is False


# ---------------------------------------------------------------------------
# Env overrides
# ---------------------------------------------------------------------------


def test_model_env_overrides_shapes() -> None:
    assert model_env_overrides("huggingface") == {"MINERU_MODEL_SOURCE": "huggingface"}
    assert model_env_overrides("huggingface", "https://hf-mirror.com/") == {
        "MINERU_MODEL_SOURCE": "huggingface",
        "HF_ENDPOINT": "https://hf-mirror.com",
    }
    # Endpoint is an HF-only concept; modelscope ignores it.
    assert model_env_overrides("modelscope", "https://hf-mirror.com") == {
        "MINERU_MODEL_SOURCE": "modelscope"
    }
    # Unknown source degrades to the default.
    assert model_env_overrides("weird")["MINERU_MODEL_SOURCE"] == "huggingface"


# ---------------------------------------------------------------------------
# Download job manager
# ---------------------------------------------------------------------------


class _FakeProc:
    def __init__(self, lines, returncode: int = 0):
        self.stdout = iter(lines)
        self._returncode = returncode
        self.terminated = False

    def wait(self) -> int:
        return -15 if self.terminated else self._returncode

    def poll(self):
        return None if not self.terminated else -15

    def terminate(self) -> None:
        self.terminated = True


def _wait_for_terminal(manager: ModelDownloadManager, timeout: float = 2.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = manager.status()["state"]
        if state != "running":
            return state
        time.sleep(0.01)
    return manager.status()["state"]


def test_manager_happy_path_and_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = ModelDownloadManager()
    monkeypatch.setattr(
        mineru_models.subprocess,
        "Popen",
        lambda *a, **k: _FakeProc(["downloading layout model...\n"]),
    )

    result = manager.start(
        downloader="/x/mineru-models-download",
        model_type="pipeline",
        source="huggingface",
    )
    assert result["ok"] is True
    assert _wait_for_terminal(manager) == "done"

    status = manager.status(0)
    assert status["lines"] == ["downloading layout model..."]
    assert status["message"] == "Download finished."
    # Cursor protocol: re-polling from next_cursor yields nothing new.
    assert manager.status(status["next_cursor"])["lines"] == []


def test_manager_nonzero_exit_is_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = ModelDownloadManager()
    monkeypatch.setattr(
        mineru_models.subprocess,
        "Popen",
        lambda *a, **k: _FakeProc(["boom\n"], returncode=3),
    )
    assert manager.start(downloader="/x/dl", model_type="pipeline", source="huggingface")["ok"]
    assert _wait_for_terminal(manager) == "failed"
    assert "code 3" in manager.status()["message"]


def test_manager_rejects_concurrent_start_and_cancels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()

    def blocking_lines():
        yield "starting\n"
        release.wait(timeout=5)

    proc = _FakeProc(blocking_lines())
    monkeypatch.setattr(mineru_models.subprocess, "Popen", lambda *a, **k: proc)

    manager = ModelDownloadManager()
    assert manager.start(downloader="/x/dl", model_type="all", source="modelscope")["ok"]
    # Busy: a second start is rejected while the first is running.
    busy = manager.start(downloader="/x/dl", model_type="pipeline", source="huggingface")
    assert busy["ok"] is False

    cancelled = manager.cancel()
    assert cancelled["ok"] is True
    release.set()
    assert _wait_for_terminal(manager) == "cancelled"


def test_manager_cancel_without_job() -> None:
    assert ModelDownloadManager().cancel()["ok"] is False


# A tqdm bar (block characters), one byte that is not UTF-8, then the last line.
_PROGRESS_CHILD = (
    "import sys\n"
    "print('model.safetensors:  50%|\\u2588\\u2588\\u258d       | 1/2', flush=True)\n"
    "sys.stdout.buffer.write(b'stray \\xff byte\\n')\n"
    "sys.stdout.buffer.flush()\n"
    "print('Models downloaded.', flush=True)\n"
)


def test_manager_reads_utf8_progress_bars_under_any_locale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # ``deeptutor start`` gives the backend PYTHONIOENCODING=utf-8 but not
    # UTF-8 mode, so the downloader wrote UTF-8 while a cp936/cp932 server
    # decoded the pipe with its ANSI code page and the pump died on the first
    # tqdm bar. A single undecodable byte must not end the log either.
    real_popen = subprocess.Popen

    def run_progress_child(_cmd, **kwargs):
        return real_popen([sys.executable, "-c", _PROGRESS_CHILD], **kwargs)

    monkeypatch.setenv("PYTHONIOENCODING", "utf-8:replace")
    monkeypatch.setattr(mineru_models.subprocess, "Popen", run_progress_child)
    monkeypatch.setattr(mineru_models, "_LINE_MIN_INTERVAL", 0.0)

    manager = ModelDownloadManager()
    assert manager.start(downloader="/x/dl", model_type="pipeline", source="huggingface")["ok"]
    assert _wait_for_terminal(manager, timeout=30) == "done"
    assert manager.status()["lines"] == [
        "model.safetensors:  50%|██▍       | 1/2",
        "stray � byte",
        "Models downloaded.",
    ]


def test_render_env_overrides_is_windows_only(monkeypatch) -> None:
    """The render-thread guard must not slow Linux/macOS.

    ``MINERU_PDF_RENDER_THREADS`` is honored on every platform (upstream
    default 3-4 workers), so serializing it unconditionally would cost every
    non-Windows user parse throughput for a Windows-only heap-corruption crash.
    """
    import deeptutor.services.parsing.engines.mineru.models as models

    monkeypatch.setattr(models.sys, "platform", "win32")
    assert render_env_overrides() == {"MINERU_PDF_RENDER_THREADS": "1"}

    monkeypatch.setattr(models.sys, "platform", "linux")
    assert render_env_overrides() == {}

    monkeypatch.setattr(models.sys, "platform", "darwin")
    assert render_env_overrides() == {}
