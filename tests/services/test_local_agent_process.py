"""Real short-lived children; no agent install, credential or network required."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys

import psutil
import pytest

from deeptutor.services.local_agents.process import _windows_command, launch_cli, resolve_cli


def _write_cli(folder: Path, suffix: str = "") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    cli = folder / ("dt-fixture" + suffix)
    cli.write_text("@echo %*\n", encoding="ascii")
    cli.chmod(0o700)
    return cli


def test_ignores_working_directory_and_untrusted_names(tmp_path, monkeypatch):
    workspace = tmp_path / "project"
    suffix = ".exe" if os.name == "nt" else ""
    fake = _write_cli(workspace, suffix)
    _write_cli(workspace / "bin", suffix)
    monkeypatch.chdir(workspace)
    entries = ["", ".", "bin", str(workspace), str(workspace / "bin")]
    if os.name != "nt":
        folder = tmp_path / "linked"
        folder.mkdir()
        (folder / fake.name).symlink_to(workspace / "bin" / fake.name)
        entries.append(str(folder))
    monkeypatch.setenv("PATH", os.pathsep.join(entries))
    for name in ("dt-fixture", "../dt-fixture", str(fake), "dt-fixture&echo"):
        assert resolve_cli(name) is None


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_world_writable_installation_is_not_auto_executed(tmp_path, monkeypatch):
    cli = _write_cli(tmp_path / "public")
    monkeypatch.setenv("PATH", str(cli.parent))
    cli.chmod(0o777)
    assert resolve_cli("dt-fixture") is None
    cli.chmod(0o755)
    cli.parent.chmod(0o777)
    assert resolve_cli("dt-fixture") is None


@pytest.mark.skipif(os.name != "nt", reason="Windows shared profile")
def test_public_path_is_not_auto_executed(tmp_path, monkeypatch):
    cli = _write_cli(tmp_path / "public/bin", ".exe")
    monkeypatch.setenv("PUBLIC", str(tmp_path / "public"))
    monkeypatch.setenv("PATH", str(cli.parent))
    assert resolve_cli("dt-fixture") is None


@pytest.mark.skipif(os.name == "nt", reason="Finder and Unix install paths")
@pytest.mark.parametrize(
    "folder",
    [
        ".local/bin",
        ".volta/bin",
        ".nvm/versions/node/v22.0.0/bin",
        "Library/Application Support/fnm/node-versions/v22.0.0/installation/bin",
    ],
)
def test_finder_minimal_path(tmp_path, monkeypatch, folder):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    for key in ("NVM_DIR", "FNM_DIR", "VOLTA_HOME"):
        monkeypatch.delenv(key, raising=False)
    cli = _write_cli(tmp_path / folder)
    assert resolve_cli("dt-fixture") == str(cli)


@pytest.mark.parametrize("manager", ["nvm", "fnm"])
def test_node_manager_fallback_uses_numeric_versions_and_respects_path(
    tmp_path, monkeypatch, manager
):
    if os.name == "nt" and manager == "nvm":
        pytest.skip("nvm-windows exposes the active version via NVM_SYMLINK")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("NVM_DIR", str(tmp_path / "nvm"))
    monkeypatch.setenv("FNM_DIR", str(tmp_path / "fnm"))
    installs = {}
    for version in ("v9.0.0", "v22.9.0", "v22.14.0"):
        if manager == "nvm":
            folder = tmp_path / "nvm/versions/node" / version / "bin"
        else:
            folder = tmp_path / "fnm/node-versions" / version / "installation"
            if os.name != "nt":
                folder /= "bin"
        installs[version] = _write_cli(folder, ".exe" if os.name == "nt" else "")
    assert resolve_cli("dt-fixture") == str(installs["v22.14.0"])
    monkeypatch.setenv("PATH", str(installs["v22.9.0"].parent))
    assert resolve_cli("dt-fixture") == str(installs["v22.9.0"])


@pytest.mark.skipif(os.name == "nt", reason="POSIX nvm defaults")
@pytest.mark.parametrize(
    "pin, expected",
    [
        ("20", "v20.15.0"),
        ("v20.9", "v20.9.1"),
        ("20.9.0", "v20.9.0"),
        ("21", "v22.0.0"),
        ("../../v20.9.0", "v22.0.0"),
        ("20; echo invalid", "v22.0.0"),
    ],
)
def test_nvm_default_only_ranks_installed_numeric_versions(tmp_path, monkeypatch, pin, expected):
    monkeypatch.setenv("NVM_DIR", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    installs = {
        v: _write_cli(tmp_path / "versions/node" / v / "bin")
        for v in ("v20.9.0", "v20.9.1", "v20.15.0", "v22.0.0")
    }
    (tmp_path / "alias").mkdir()
    (tmp_path / "alias/default").write_text(pin + "\n", encoding="ascii")
    assert resolve_cli("dt-fixture") == str(installs[expected])
    monkeypatch.setenv("PATH", str(installs["v22.0.0"].parent))
    assert resolve_cli("dt-fixture") == str(installs["v22.0.0"])


@pytest.mark.skipif(os.name == "nt", reason="symlink creation requires elevated rights on Windows")
def test_fnm_default_must_resolve_to_a_local_installation(tmp_path, monkeypatch):
    root = tmp_path / "fnm"
    monkeypatch.setenv("FNM_DIR", str(root))
    monkeypatch.setenv("NVM_DIR", str(tmp_path / "unused"))
    monkeypatch.setenv("PATH", "")
    old = _write_cli(root / "node-versions/v20.9.0/installation/bin")
    latest = _write_cli(root / "node-versions/v22.0.0/installation/bin")
    alias = root / "aliases/default"
    alias.parent.mkdir()
    alias.symlink_to(old.parent.parent)
    assert resolve_cli("dt-fixture") == str(old)
    alias.unlink()
    outside = _write_cli(tmp_path / "outside/node-versions/v20.9.0/installation/bin")
    alias.symlink_to(outside.parent.parent)
    assert resolve_cli("dt-fixture") == str(latest)
    # A version directory linked out of the manager root cannot promote it either.
    alias.unlink()
    redirected = root / "node-versions/v24.0.0"
    redirected.symlink_to(outside.parent.parent.parent)
    alias.symlink_to(redirected / "installation")
    assert resolve_cli("dt-fixture") == str(latest)


@pytest.mark.skipif(os.name != "nt", reason="native Windows batch launch")
@pytest.mark.parametrize("suffix", [".cmd", ".bat"])
@pytest.mark.asyncio
async def test_windows_npm_shim(tmp_path, monkeypatch, suffix):
    appdata = tmp_path / "中文 用户"
    cli = _write_cli(appdata / "npm", suffix)
    _write_cli(cli.parent, ".ps1")
    _write_cli(cli.parent, ".exe")
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("PATHEXT", f".PS1;{suffix.upper()};.EXE")
    assert resolve_cli("dt-fixture") == str(cli)
    args = (
        "app-server",
        "-c",
        "features.shell_tool=false",
        "-c",
        "notify=[]",
        "-c",
        "mcp_servers={}",
    )
    async with launch_cli(str(cli), *args, cwd=str(tmp_path)) as child:
        out, _ = await asyncio.wait_for(child.communicate(), 5)
        assert child.returncode == 0
        assert out.decode().strip() == " ".join(args)


def test_batch_rejects_substitutions_and_shell_metacharacters():
    for text in ("&echo", "x|echo", "%PATH%", "!PATH!", "foo\nbar", 'foo"bar', ">out", "^&"):
        with pytest.raises(ValueError):
            _windows_command("test.cmd", (text,))
        with pytest.raises(ValueError):
            _windows_command(f"{text}/cli.bat", ())


@pytest.mark.asyncio
async def test_child_has_only_selected_environment_and_bounded_streams(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPTUTOR_TOKEN", "dummy")
    monkeypatch.setenv("NODE_OPTIONS", "--unknown")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    code = """
import json, os, sys
print(json.dumps([os.getenv(k) for k in ("DEEPTUTOR_TOKEN","OPENAI_API_KEY","NODE_OPTIONS","CODEX_HOME")]))
print("noisy cli", file=sys.stderr)
print("a" * 100000)
print(sys.stdin.readline().strip())
sys.exit(7)
"""
    async with launch_cli(sys.executable, "-c", code, cwd=str(tmp_path)) as child:
        assert child.stdout and child.stdin and child.stderr is None
        child.stdin.write(b"hello\n")
        assert json.loads(await child.stdout.readline()) == [None, None, None, str(tmp_path)]
        assert len((await child.stdout.readline()).strip()) == 100000
        assert (await child.stdout.readline()).strip() == b"hello"
        assert await asyncio.wait_for(child.wait(), 5) == 7


@pytest.mark.asyncio
async def test_missing_executable_and_stderr_opt_in(tmp_path):
    with pytest.raises(ValueError):
        async with launch_cli("relative", "--version", cwd=str(tmp_path)):
            pytest.fail("bare command")
    with pytest.raises(FileNotFoundError):
        async with launch_cli(str(tmp_path / "missing.exe"), cwd=str(tmp_path)):
            pytest.fail("missing executable")
    async with launch_cli(
        sys.executable,
        "-c",
        "import sys; print('v1.0', file=sys.stderr)",
        cwd=str(tmp_path),
        include_stderr=True,
    ) as child:
        out, _ = await asyncio.wait_for(child.communicate(), 5)
        assert out.strip() == b"v1.0"


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["timeout", "cancel", "shim-exit"])
async def test_cleanup_descendants_even_if_shim_exits_first(tmp_path, stop):
    source = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
print(child.pid, flush=True)
if sys.argv[1] != 'shim-exit':
    time.sleep(30)
"""
    ready = asyncio.Event()
    pids = []

    async def run():
        async with launch_cli(sys.executable, "-c", source, stop, cwd=str(tmp_path)) as child:
            assert child.stdout
            pids.extend([child.pid, int(await child.stdout.readline())])
            ready.set()
            await asyncio.wait_for(child.stdout.read(), 0.3 if stop != "cancel" else 10)

    task = asyncio.create_task(run())
    await asyncio.wait_for(ready.wait(), 8)
    if stop == "cancel":
        task.cancel()
    with pytest.raises(asyncio.CancelledError if stop == "cancel" else TimeoutError):
        await task
    for pid in pids:
        for _ in range(50):
            try:
                if psutil.Process(pid).status() in {psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD}:
                    break
            except psutil.NoSuchProcess:
                break
            await asyncio.sleep(0.02)
        else:
            pytest.fail("CLI process tree survived cleanup")
