"""A packaged backend can use an operator-selected rendering environment."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from deeptutor.services import manim_runtime as runtime


@pytest.fixture(autouse=True)
def clear_probe_cache(monkeypatch):
    monkeypatch.delenv(runtime.ENV_NAME, raising=False)
    runtime._PROBE_RESULTS.clear()
    yield
    runtime._PROBE_RESULTS.clear()


def fake_probe(monkeypatch, *, version="0.22.1", error="", output=None):
    calls = []

    class Process:
        returncode = 1 if error else 0

        def __init__(self, argv, **kwargs):
            calls.append((argv, kwargs))
            text = (
                output
                if output is not None
                else "DEEPTUTOR_MANIM=" + json.dumps({"version": version})
            )
            kwargs["stdout"].write((error or text).encode())

        def wait(self, **kwargs):
            return self.returncode

    monkeypatch.setattr(runtime.subprocess, "Popen", Process)
    return calls


def select_external(monkeypatch, tmp_path):
    # Use a symlink with spaces: resolving it would incorrectly leave the venv.
    python = tmp_path / "renderer with spaces" / Path(sys.executable).name
    python.parent.mkdir()
    if os.name == "nt":
        python.write_bytes(b"fixture")
    else:
        python.symlink_to(sys.executable)
    monkeypatch.setenv(runtime.ENV_NAME, str(python))
    return python


def test_default_preserves_the_backend_interpreter_and_environment(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/backend/source")
    selected = runtime.resolve_manim_runtime()
    assert selected.python == sys.executable
    assert selected.command("-m", "manim") == [sys.executable, "-m", "manim"]
    assert selected.env["PYTHONPATH"] == "/backend/source"


def test_external_runtime_keeps_venv_path_and_isolates_backend_imports(monkeypatch, tmp_path):
    python = select_external(monkeypatch, tmp_path)
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE", "PYTHONSTARTUP", "VIRTUAL_ENV"):
        monkeypatch.setenv(key, "/backend/path")
    selected = runtime.resolve_manim_runtime()
    assert selected.python == str(python)
    assert selected.command("-m", "manim") == [str(python), "-I", "-m", "manim"]
    assert selected.env["PATH"].split(os.pathsep)[0] == str(python.parent)
    assert "PYTHONPATH" not in selected.env
    assert "PYTHONHOME" not in selected.env
    assert "VIRTUAL_ENV" not in selected.env
    assert selected.env["PYTHONNOUSERSITE"] == "1"


@pytest.mark.parametrize(
    "path",
    ["python3", "./python3", "/nonexistent/deeptutor-python", "~deeptutor-no-such-user/python"],
)
def test_invalid_explicit_path_fails_without_backend_fallback(monkeypatch, path):
    monkeypatch.setenv(runtime.ENV_NAME, path)
    with pytest.raises(runtime.ManimRuntimeError, match=runtime.ENV_NAME):
        runtime.require_manim_runtime()


def test_native_import_failure_is_reported_even_when_the_package_exists(monkeypatch):
    fake_probe(monkeypatch, error="ImportError: different Team IDs")
    with pytest.raises(runtime.ManimRuntimeError, match="different Team IDs"):
        runtime.require_manim_runtime()


@pytest.mark.parametrize("version", ["0.18.0", "invalid"])
def test_incompatible_or_invalid_manim_version_is_not_ready(monkeypatch, version):
    fake_probe(monkeypatch, version=version)
    assert runtime.manim_runtime_issues(include_tools=False)


@pytest.mark.parametrize(
    "output", ["", "DEEPTUTOR_MANIM=[]", 'DEEPTUTOR_MANIM={"version": 12}', "DEEPTUTOR_MANIM=bad"]
)
def test_malformed_probe_output_fails_closed(monkeypatch, output):
    fake_probe(monkeypatch, output=output)
    with pytest.raises(runtime.ManimRuntimeError):
        runtime.require_manim_runtime()


def test_import_probe_is_cached_but_changes_to_runtime_and_path_are_checked(monkeypatch, tmp_path):
    calls = fake_probe(monkeypatch)
    monkeypatch.setattr(runtime.time, "monotonic", lambda: 1)
    runtime.require_manim_runtime()
    runtime.require_manim_runtime()
    assert len(calls) == 1
    monkeypatch.setenv("PATH", "/a/different/path")
    runtime.require_manim_runtime()
    assert len(calls) == 2
    select_external(monkeypatch, tmp_path)
    runtime.require_manim_runtime()
    assert len(calls) == 3
    monkeypatch.setattr(runtime.time, "monotonic", lambda: 31)
    runtime.require_manim_runtime()
    assert len(calls) == 4


def test_concurrent_execution_checks_share_one_probe_and_its_result(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError
    import threading

    started = threading.Event()
    release = threading.Event()
    calls = fake_probe(monkeypatch)
    process_type = runtime.subprocess.Popen

    def wait(self, **_kwargs):
        started.set()
        assert release.wait(timeout=5)
        return self.returncode

    monkeypatch.setattr(process_type, "wait", wait)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(runtime.manim_runtime_issues, include_tools=False)
        assert started.wait(timeout=5)
        try:
            second = pool.submit(runtime.manim_runtime_issues, include_tools=False)
            with pytest.raises(TimeoutError):
                second.result(timeout=0.1)
            assert len(calls) == 1
        finally:
            release.set()
        assert first.result(timeout=5) == []
        assert second.result(timeout=5) == []
    assert runtime.manim_runtime_issues(include_tools=False) == []
    assert len(calls) == 1


def test_probe_cache_ttl_starts_after_a_slow_import_finishes(monkeypatch):
    clock = [1]
    monkeypatch.setattr(runtime.time, "monotonic", lambda: clock[0])
    calls = fake_probe(monkeypatch)

    def wait(self, **_kwargs):
        clock[0] = 61
        return self.returncode

    monkeypatch.setattr(runtime.subprocess.Popen, "wait", wait)
    runtime.require_manim_runtime()
    clock[0] = 62
    runtime.require_manim_runtime()
    assert len(calls) == 1


def test_probe_timeout_kills_and_reaps_its_process_tree(monkeypatch):
    killed = []
    waits = []

    class Process:
        pid = 12345

        def __init__(self, *_args, **kwargs):
            assert kwargs["start_new_session"] == (os.name != "nt")

        def wait(self, *, timeout):
            waits.append(timeout)
            if len(waits) == 1:
                raise subprocess.TimeoutExpired("python", timeout)
            return -9

    monkeypatch.setattr(runtime.subprocess, "Popen", Process)
    monkeypatch.setattr("deeptutor.runtime.process.kill_process_tree", killed.append)
    with pytest.raises(runtime.ManimRuntimeError, match="timed out"):
        runtime.require_manim_runtime()
    assert killed == [12345]
    assert waits == [runtime.PROBE_TIMEOUT, 5]


def test_module_readiness_checks_selected_runtime_and_its_tools(monkeypatch, tmp_path):
    from deeptutor.modules import catalog

    python = select_external(monkeypatch, tmp_path)
    monkeypatch.setenv("PATH", str(python.parent))
    fake_probe(monkeypatch)
    for name in ("ffmpeg", "latex", "dvisvgm"):
        file = python.parent / (name + ".exe" if os.name == "nt" else name)
        file.write_bytes(b"fixture")
        file.chmod(0o755)
    monkeypatch.setattr(catalog, "installed", lambda name: name in {"core", "renderer-manim"})
    monkeypatch.setattr(catalog, "selection", lambda: {})
    monkeypatch.setattr(catalog, "source_checkout", lambda: True)
    row = next(row for row in catalog.module_statuses() if row["id"] == "renderer-manim")
    assert row["ready"] is True
    (python.parent / ("dvisvgm.exe" if os.name == "nt" else "dvisvgm")).unlink()
    row = next(row for row in catalog.module_statuses() if row["id"] == "renderer-manim")
    assert row["ready"] is False
    assert any("dvisvgm" in issue for issue in row["issues"])


def test_chat_availability_never_probes_an_optional_renderer(monkeypatch):
    from deeptutor.app import DeepTutorApp

    def unexpected_probe():
        pytest.fail("Chat availability waited on an unrelated native import")

    monkeypatch.setattr(runtime, "manim_runtime_issues", unexpected_probe)
    assert DeepTutorApp().get_capability_availability("chat").available


def test_web_module_inventory_does_not_probe_optional_native_dependencies(monkeypatch):
    from deeptutor.api.routers.modules import list_modules

    monkeypatch.setattr(
        runtime, "_probe_runtime", lambda *_args: pytest.fail("Web inventory probed Manim")
    )
    row = next(row for row in list_modules()["modules"] if row["id"] == "renderer-manim")
    assert row["installed"] and row["enabled"]
    assert row["ready"] is None
    assert not row["issues"]


def test_web_module_inventory_reuses_a_recent_verified_probe(monkeypatch):
    from deeptutor.api.routers.modules import list_modules

    calls = fake_probe(monkeypatch)
    monkeypatch.setattr(runtime.shutil, "which", lambda *_args, **_kwargs: "/tools/bin")
    assert runtime.manim_runtime_issues() == []
    row = next(row for row in list_modules()["modules"] if row["id"] == "renderer-manim")
    assert row["ready"] is True
    assert len(calls) == 1


def test_disabled_renderer_inventory_does_not_probe_native_dependencies(monkeypatch):
    from deeptutor.modules import catalog

    monkeypatch.setattr(catalog, "selection", lambda: {"renderer-manim": False})
    monkeypatch.setattr(
        runtime, "manim_runtime_issues", lambda **_kwargs: pytest.fail("disabled renderer probed")
    )
    rows = catalog.module_statuses(names=["renderer-manim"])
    assert len(rows) == 1
    assert rows[0]["enabled"] is False and rows[0]["ready"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("issues", [[], ["native import failed"]])
async def test_settings_readiness_uses_selected_runtime_off_the_event_loop(monkeypatch, issues):
    import threading

    from deeptutor.services.config import readiness
    from deeptutor.services.config.model_catalog import SERVICE_NAMES

    caller_thread = threading.get_ident()

    def probe(*, include_tools=True):
        assert threading.get_ident() != caller_thread
        # Missing formula tools must not disable plain-text/geometry visualizers.
        assert include_tools is False
        return issues

    monkeypatch.setattr(runtime, "manim_runtime_issues", probe)
    monkeypatch.setattr(
        "deeptutor.modules.catalog.module_enabled",
        lambda name: name in {"visualize", "renderer-manim"},
    )
    catalog = {
        "services": {
            name: {"active_profile_id": None, "active_model_id": None, "profiles": []}
            for name in SERVICE_NAMES
        }
    }
    monkeypatch.setattr(
        "deeptutor.services.config.get_model_catalog_service",
        lambda: SimpleNamespace(load=lambda: catalog),
    )
    settings = SimpleNamespace(
        load_document_parsing=lambda **_: {},
        load_integrations=lambda **_: {},
        load_system=lambda **_: {},
    )
    monkeypatch.setattr("deeptutor.services.config.get_runtime_settings_service", lambda: settings)
    monkeypatch.setattr(
        "deeptutor.services.settings.interface_settings.get_enabled_optional_tools", lambda: []
    )
    registry = SimpleNamespace(
        public_catalog=lambda: [{"id": "manim_video", "installed": True, "enabled": True}]
    )
    monkeypatch.setattr("deeptutor.visualizers.registry.get_visualizer_registry", lambda: registry)
    result = await readiness.build_settings_readiness()
    row = next(row for row in result["rows"] if row["id"] == "visualizer.manim_video")
    assert row["available"] is (not issues)


@pytest.mark.asyncio
async def test_renderer_and_probe_use_the_same_runtime_and_argv(monkeypatch, tmp_path):
    from io import BytesIO

    from deeptutor.agents.math_animator import layout_probe, renderer

    python = select_external(monkeypatch, tmp_path)
    selected = runtime.resolve_manim_runtime()
    commands = []

    def popen(argv, **kwargs):
        commands.append((argv, kwargs))
        return SimpleNamespace(
            stdout=BytesIO(b""), stderr=BytesIO(b"intentional render error"), wait=lambda: 1
        )

    monkeypatch.setattr(renderer.subprocess, "Popen", popen)
    service = renderer.ManimRenderService("fixture", output_dir=tmp_path, runtime=selected)
    with pytest.raises(renderer.ManimRenderError, match="intentional render error"):
        await service._run_manim(
            code_path=tmp_path / "scene.py", scene_name="S", quality="low", save_last_frame=False
        )

    class Probe:
        returncode = 0

        async def communicate(self):
            return b'{"issues": []}', b""

    async def spawn(*argv, **kwargs):
        commands.append((list(argv), kwargs))
        return Probe()

    monkeypatch.setattr(layout_probe.asyncio, "create_subprocess_exec", spawn)
    review = await layout_probe.geometry_review("class S(Scene): pass", runtime=selected)
    assert review is not None and review.passed
    assert len(commands) == 2
    assert commands[0][0][:4] == [str(python), "-I", "-m", "manim"]
    assert commands[1][0][:2] == [str(python), "-I"]
    assert all(kwargs["env"] is selected.env for _, kwargs in commands)


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["standalone", "book", "visualize"])
async def test_all_entrypoints_validate_explicit_runtime_before_generation(monkeypatch, entry):
    from deeptutor.agents.math_animator.capability import MathAnimatorCapability
    from deeptutor.agents.visualize.capability import VisualizeCapability
    from deeptutor.book.blocks.animation import AnimationGenerator, GenerationFailure

    monkeypatch.setenv(runtime.ENV_NAME, "/nonexistent/deeptutor-python")
    if entry == "book":
        call = AnimationGenerator()._generate(None)
        error = GenerationFailure
    elif entry == "visualize":
        call = VisualizeCapability()._run_manim_path(
            context=None,
            stream=None,
            render_type="manim_video",
            visualize_config=None,
            history_context="",
        )
        error = runtime.ManimRuntimeError
    else:
        call = MathAnimatorCapability().run(None, None)
        error = runtime.ManimRuntimeError
    with pytest.raises(error, match=runtime.ENV_NAME):
        await call


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["standalone", "book", "visualize"])
async def test_all_entrypoints_forward_the_checked_runtime(monkeypatch, tmp_path, entry):
    from deeptutor.agents.math_animator.capability import MathAnimatorCapability
    from deeptutor.agents.visualize.capability import VisualizeCapability
    from deeptutor.book.blocks.animation import AnimationGenerator, GenerationFailure

    python = select_external(monkeypatch, tmp_path)
    fake_probe(monkeypatch)
    config = SimpleNamespace(api_key="", base_url=None, api_version=None, model="fixture")
    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: config)
    captured = []

    class ReachedPipeline(Exception):
        pass

    def pipeline(**kwargs):
        captured.append(kwargs["manim_runtime"])
        raise ReachedPipeline("checked runtime reached pipeline")

    monkeypatch.setattr("deeptutor.agents.math_animator.pipeline.MathAnimatorPipeline", pipeline)
    context = SimpleNamespace(
        status_language="en",
        language="en",
        config_overrides={},
        runtime=SimpleNamespace(workspace=None),
    )
    if entry == "book":
        context.block = SimpleNamespace(params={}, id="block")
        context.chapter = SimpleNamespace(title="Circle", summary="", learning_objectives=[])
        context.book_id = "book"
        call = AnimationGenerator()._generate(context)
        error = GenerationFailure
    elif entry == "visualize":
        call = VisualizeCapability()._run_manim_path(
            context=context,
            stream=None,
            render_type="manim_video",
            visualize_config=SimpleNamespace(
                quality="low", style_hint="", enable_visual_review=False
            ),
            history_context="",
        )
        error = ReachedPipeline
    else:
        call = MathAnimatorCapability().run(context, None)
        error = ReachedPipeline
    with pytest.raises(error, match="checked runtime reached pipeline"):
        await call
    assert len(captured) == 1
    assert captured[0].python == str(python)


@pytest.mark.asyncio
async def test_pipeline_keeps_one_runtime_for_render_and_both_layout_checks(monkeypatch, tmp_path):
    from deeptutor.agents.math_animator import pipeline as pipeline_module
    from deeptutor.agents.math_animator.models import RenderResult, VisualReviewResult
    from deeptutor.agents.math_animator.request_config import MathAnimatorRequestConfig

    select_external(monkeypatch, tmp_path)
    selected = runtime.resolve_manim_runtime()
    pipeline = pipeline_module.MathAnimatorPipeline.__new__(pipeline_module.MathAnimatorPipeline)
    pipeline.manim_runtime = selected
    pipeline.workspace_output_dir = tmp_path
    pipeline.workspace_root = tmp_path
    pipeline.workspace_id = ""
    pipeline.enable_visual_review = False
    seen = []

    class Renderer:
        def __init__(self, *_args, runtime, **_kwargs):
            seen.append(runtime)

        async def render(self, **_kwargs):
            return RenderResult(output_mode="video")

    async def review(_code, *, runtime):
        seen.append(runtime)
        return VisualReviewResult(passed=True)

    monkeypatch.setattr(pipeline_module, "ManimRenderService", Renderer)
    monkeypatch.setattr(
        pipeline_module, "get_math_animator_params", lambda: {"repair_timeout": 180}
    )
    monkeypatch.setattr("deeptutor.agents.math_animator.layout_probe.geometry_review", review)
    monkeypatch.setenv(runtime.ENV_NAME, "/nonexistent/changed-after-start")
    await pipeline.run_render(
        turn_id="snapshot",
        user_input="Draw a circle",
        initial_code="class S(Scene): pass",
        request_config=MathAnimatorRequestConfig(output_mode="video"),
    )
    assert len(seen) == 3
    assert all(item is selected for item in seen)
