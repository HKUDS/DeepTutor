"""Install and fetch commands write UTF-8, whatever the server's ANSI code page is."""

from __future__ import annotations

import subprocess
import sys

import pytest

from deeptutor.modules import lifecycle as modules
from deeptutor.plugins import lifecycle as plugins
from deeptutor.services.cli_apps import installer
from deeptutor.services.skill.hub import CommandProvider, HubError

# Node, git and uv write UTF-8; cp936 cannot decode the check mark before a space.
_CHILD = (
    "import sys; sys.stdout.buffer.write(b'\\xe2\\x9c\\x94 utf8=%d' % sys.flags.utf8_mode);"
    " sys.exit(int(sys.argv[1]))"
)
_OUTPUT = "\u2714 utf8=1"


@pytest.fixture(autouse=True)
def legacy_code_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """Decode with cp936 when a call leaves ``encoding`` unset, as zh-CN Windows does."""

    class Popen(subprocess.Popen):
        def __init__(self, *args, **kwargs) -> None:
            if kwargs.get("text") and not kwargs.get("encoding"):
                kwargs["encoding"] = "cp936"
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Popen)


def _argv(code: int) -> list[str]:
    return [sys.executable, "-c", _CHILD, str(code)]


@pytest.mark.parametrize("code", [0, 1])
def test_plugin_install_keeps_the_output(code: int) -> None:
    assert plugins._run_command(_argv(code), env=plugins._clean_env()) == (code, _OUTPUT)


@pytest.mark.parametrize("code", [0, 1])
def test_cli_app_install_keeps_the_output(code: int) -> None:
    assert installer._run(_argv(code), env=installer._clean_env()) == (code, _OUTPUT)


def test_module_install_keeps_the_output() -> None:
    assert modules._pip(_argv(0)) == _OUTPUT
    with pytest.raises(modules.ModuleLifecycleError, match=_OUTPUT):
        modules._pip(_argv(1))


def test_skill_fetch_failure_reports_the_output(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("deeptutor.services.skill.hub.resolve_cli_command", lambda _argv_: _argv(1))
    with pytest.raises(HubError, match=_OUTPUT):
        CommandProvider("myhub", fetch_cmd="myhub pull {slug}").fetch("demo")
