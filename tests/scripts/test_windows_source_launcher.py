"""Exercise the source launcher through the Windows command interpreter."""

import os
from pathlib import Path
import subprocess

import pytest


@pytest.mark.skipif(os.name != "nt", reason="requires cmd.exe")
def test_windows_source_launcher_forwards_cli_help(tmp_path):
    launcher = Path(__file__).resolve().parents[2] / "start_deeptutor.bat"
    result = subprocess.run(
        ["cmd.exe", "/d", "/c", str(launcher), "--help"],
        input="\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        env={**os.environ, "DEEPTUTOR_HOME": str(tmp_path)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--home" in result.stdout
