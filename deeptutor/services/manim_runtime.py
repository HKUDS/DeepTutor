"""Operator-selected Manim runtime, separate from the packaged backend Python.

Only the process environment can select an executable. Model output, turn
options and user-editable settings must never become a command here.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from packaging.requirements import Requirement
from packaging.version import InvalidVersion

MANIM_MISSING = "manim_runtime_missing"
MANIM_TEX_MISSING = "manim_tex_missing"
ENV_NAME = "DEEPTUTOR_MANIM_PYTHON"
PROBE_TIMEOUT = 60
_PROBE_LOCK = threading.Lock()
_PROBE_RESULTS: OrderedDict[tuple, tuple[float, tuple[str, str]]] = OrderedDict()
_INSTALL_HINT = (
    f"For desktop builds, set {ENV_NAME} to the absolute Python path of an independent "
    "environment containing Manim. A venv made from a library-validated bundled Python "
    "can retain its signing restrictions. See apps/desktop/README.md."
)
_PROBE = (
    "import importlib.metadata, json; import manim; "
    "print('DEEPTUTOR_MANIM=' + json.dumps({'version': importlib.metadata.version('manim')}))"
)


class ManimRuntimeError(RuntimeError):
    """The selected renderer is missing, unusable or incompatible."""

    retryable = True

    def __init__(self, message: str, error_code: str = "manim_external_invalid"):
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True)
class ManimRuntime:
    python: str
    external: bool
    env: dict[str, str] = field(repr=False, compare=False)

    def command(self, *args: str) -> list[str]:
        # Isolate external Python from the backend's source path and user site.
        return [self.python, *(["-I"] if self.external else []), *args]


def resolve_manim_runtime() -> ManimRuntime:
    configured = os.environ.get(ENV_NAME, "").strip()
    try:
        python = str(Path(configured).expanduser()) if configured else sys.executable
        valid = not configured or (
            Path(python).is_absolute() and Path(python).is_file() and os.access(python, os.X_OK)
        )
    except (OSError, RuntimeError, ValueError):
        valid = False
    if not valid:
        raise ManimRuntimeError(
            f"{ENV_NAME} must name an existing executable Python path. {_INSTALL_HINT}"
        )
    if configured:
        return external_runtime(Path(python))
    from deeptutor.services.manim_install import managed_python

    managed = managed_python()
    if managed:
        directory = managed.parent if os.name == "nt" else managed.parent.parent
        return external_runtime(managed, directory)
    return ManimRuntime(python=sys.executable, external=False, env=os.environ.copy())


def external_runtime(python: Path, directory: Path | None = None) -> ManimRuntime:
    # Do not resolve a venv symlink: doing so loses its site-packages.
    env = os.environ.copy()
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE", "PYTHONSTARTUP", "VIRTUAL_ENV"):
        env.pop(key, None)
    paths = [python.parent]
    if directory:
        paths.extend(
            [directory / "Scripts", directory / "Library/bin", *(directory / "tex/bin").glob("*")]
        )
        env["FONTCONFIG_FILE"] = str(directory / "manim-fonts.conf")
        env["FONTCONFIG_PATH"] = str(directory)
    env["PYTHONNOUSERSITE"] = "1"
    env["PATH"] = os.pathsep.join([*(str(item) for item in paths), env.get("PATH", "")])
    return ManimRuntime(python=str(python), external=True, env=env)


def _probe_runtime(runtime: ManimRuntime) -> tuple[str, str]:
    # Native imports can fail despite find_spec succeeding (notably macOS
    # library validation). Keep both output and execution time bounded.
    try:
        with tempfile.TemporaryFile() as output:
            process = subprocess.Popen(
                runtime.command("-c", _PROBE),
                env=runtime.env,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=os.name != "nt",
            )
            try:
                process.wait(timeout=PROBE_TIMEOUT)
            except subprocess.TimeoutExpired:
                from deeptutor.runtime.process import kill_process_tree

                kill_process_tree(process.pid)
                process.wait(timeout=5)
                return "", f"Manim import timed out after {PROBE_TIMEOUT} seconds"
            output.seek(0, os.SEEK_END)
            output.seek(max(0, output.tell() - 4096))
            text = output.read().decode("utf-8", errors="replace").strip()
        if process.returncode:
            return "", text[-1500:] or f"Python exited with code {process.returncode}"
        for line in reversed(text.splitlines()):
            if line.startswith("DEEPTUTOR_MANIM="):
                data = json.loads(line.removeprefix("DEEPTUTOR_MANIM="))
                version = data.get("version") if isinstance(data, dict) else None
                if isinstance(version, str) and version:
                    return version, ""
        return "", "Python returned no Manim version"
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return "", str(exc)


def _cached_probe(runtime: ManimRuntime, *, probe: bool, refresh: bool) -> tuple[str, str] | None:
    key = (
        runtime,
        runtime.env.get("PATH", ""),
        runtime.env.get("PYTHONPATH", ""),
        runtime.env.get("PYTHONHOME", ""),
    )
    # Inventory reads never wait or launch subprocesses. Execution callers
    # share one probe, with its TTL starting only after the import finishes.
    if not _PROBE_LOCK.acquire(blocking=probe):
        return None
    try:
        cached = _PROBE_RESULTS.get(key)
        if not refresh and cached and time.monotonic() - cached[0] < 30:
            _PROBE_RESULTS.move_to_end(key)
            return cached[1]
        if not probe:
            return None
        result = _probe_runtime(runtime)
        _PROBE_RESULTS[key] = (time.monotonic(), result)
        _PROBE_RESULTS.move_to_end(key)
        while len(_PROBE_RESULTS) > 16:
            _PROBE_RESULTS.popitem(last=False)
        return result
    finally:
        _PROBE_LOCK.release()


def manim_runtime_issues(
    runtime: ManimRuntime | None = None,
    *,
    include_tools: bool = True,
    probe: bool = True,
    refresh: bool = False,
) -> list[str] | None:
    try:
        runtime = runtime or resolve_manim_runtime()
    except ManimRuntimeError as exc:
        return [str(exc)]
    result = _cached_probe(runtime, probe=probe, refresh=refresh)
    if result is None:
        return None
    version, error = result
    issues = []
    if error:
        issues.append(f"Manim could not run with {runtime.python}: {error}. {_INSTALL_HINT}")
    else:
        from deeptutor.modules.catalog import manifests

        requirements = manifests()["renderer-manim"]["requirements"]
        requirement = next(
            Requirement(raw) for raw in requirements if Requirement(raw).name == "manim"
        )
        try:
            if version not in requirement.specifier:
                issues.append(f"Requires {requirement}; selected Python has Manim {version}")
        except InvalidVersion:
            issues.append(f"Selected Python returned an invalid Manim version: {version}")
    if include_tools:
        from deeptutor.modules.catalog import manifests

        for executable in manifests()["renderer-manim"]["executables"]:
            if shutil.which(executable, path=runtime.env.get("PATH", "")) is None:
                issues.append(f"Missing executable in Manim runtime PATH: {executable}")
    return issues


def require_manim_runtime() -> ManimRuntime:
    runtime = resolve_manim_runtime()
    # Plain Text and geometry scenes need no TeX; module readiness also reports
    # the formula toolchain, while actual MathTex failures retain their stderr.
    issues = manim_runtime_issues(runtime, include_tools=False)
    if issues:
        raise ManimRuntimeError(
            "\n".join(issues),
            "manim_external_invalid" if os.environ.get(ENV_NAME, "").strip() else MANIM_MISSING,
        )
    return runtime
