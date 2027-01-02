from __future__ import annotations

import json
from pathlib import Path
import zipfile

import pytest

from deeptutor.core.context import UnifiedContext
from deeptutor.core.tool_protocol import ToolResult
from deeptutor.visualizers.protocol import VISUALIZATION_RESULT_KEY
from deeptutor.visualizers.registry import VisualizerRegistry
from deeptutor.visualizers.store import VisualizerStore, VisualizerStoreError
from deeptutor.visualizers.tool import SubmitVisualizationTool


def _registry(tmp_path: Path) -> VisualizerRegistry:
    return VisualizerRegistry(
        store=VisualizerStore(
            root=tmp_path / "visualizers",
            state_file=tmp_path / "settings" / "visualizers.json",
        )
    )


def _plugin_zip(path: Path, *, visualizer_id: str = "number_line") -> Path:
    manifest = {
        "id": visualizer_id,
        "version": "1.2.0",
        "display_name": "Number Line",
        "description": "Interactive number-line renderer.",
        "render_target": "iframe",
        "renderer_entry": "index.html",
        "payload_format": "application/json",
        "payload_kind": "json",
        "payload_schema": {
            "type": "object",
            "required": ["min", "max", "points"],
            "properties": {
                "min": {"type": "number"},
                "max": {"type": "number"},
                "points": {"type": "array", "items": {"type": "number"}},
            },
            "additionalProperties": False,
        },
        "prompt": "Return strict JSON containing min, max and points.",
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("visualizer.json", json.dumps(manifest))
        archive.writestr(
            "index.html",
            "<script>addEventListener('message', event => document.body.textContent = JSON.stringify(event.data.payload))</script>",
        )
    return path


def test_registry_lifecycle_for_bundled_and_imported_types(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    assert registry.get("svg") is not None
    assert registry.get("geogebra") is None

    registry.install_bundled("geogebra")
    assert registry.get("geogebra") is not None
    registry.set_enabled("geogebra", False)
    assert registry.get("geogebra") is None
    assert registry.get("geogebra", require_enabled=False) is not None
    registry.uninstall("geogebra")
    assert registry.get("geogebra", require_enabled=False) is None

    plugin = registry.install_archive(_plugin_zip(tmp_path / "number-line.zip"))
    assert plugin.origin == "user"
    assert registry.asset_path("number_line", "index.html").is_file()
    ok, _, error = plugin.validate_payload('{"min":0,"max":10}')
    assert ok is False
    assert "schema violation" in error
    ok, data, error = plugin.validate_payload('{"min":0,"max":10,"points":[2,5,8]}')
    assert ok is True, error
    assert data["points"] == [2, 5, 8]
    assert "Payload JSON Schema" in registry.prompt_catalog("number_line")
    registry.uninstall("number_line")
    assert registry.get("number_line", require_enabled=False) is None


def test_lifecycle_mutators_accept_mixed_case_ids(tmp_path: Path) -> None:
    # ``get`` normalizes the id (strip + lower) but the lifecycle mutators keyed
    # the catalog with the raw id, so a valid id in a different case was rejected
    # as "not installed"/"not found" even though ``get`` accepts it.
    registry = _registry(tmp_path)

    registry.install_bundled("GeoGebra")
    assert registry.get("geogebra") is not None

    registry.set_enabled("GeoGebra", False)
    assert registry.get("geogebra") is None
    assert registry.get("geogebra", require_enabled=False) is not None

    registry.uninstall("GeoGebra")
    assert registry.get("geogebra", require_enabled=False) is None


def test_import_rejects_reserved_id_and_path_traversal(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    with pytest.raises(VisualizerStoreError, match="reserved"):
        registry.install_archive(_plugin_zip(tmp_path / "reserved.zip", visualizer_id="svg"))

    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("../visualizer.json", "{}")
    with pytest.raises(VisualizerStoreError, match="illegal package path"):
        registry.install_archive(bad)


def test_core_visualizer_quality_gates(tmp_path: Path) -> None:
    registry = _registry(tmp_path)

    chart = registry.get("chartjs")
    assert chart is not None
    ok, _, error = chart.validate_payload('{"type":"line","data":{}}')
    assert ok is False
    assert "datasets" in error
    ok, data, error = chart.validate_payload(
        json.dumps(
            {
                "type": "line",
                "data": {
                    "labels": ["Week 1", "Week 2"],
                    "datasets": [{"label": "Recall", "data": [0.6, 0.8]}],
                },
                "options": {"responsive": True},
            }
        )
    )
    assert ok is True, error
    assert data["data"]["datasets"][0]["label"] == "Recall"

    mindmap = registry.get("mindmap")
    assert mindmap is not None
    assert mindmap.manifest.core is True
    assert mindmap.manifest.native_renderer == "mermaid"
    assert mindmap.manifest.payload_format == "text/vnd.mermaid"
    ok, _, error = mindmap.validate_payload("mindmap\n  Root")
    assert ok is False
    assert "child branch" in error
    ok, data, error = mindmap.validate_payload(
        "mindmap\n  Root((Learning))\n    Memory\n      Recall"
    )
    assert ok is True, error
    assert data.startswith("mindmap\n  Root((Learning))")

    dirty_mindmap = (
        "mindmap\n"
        "  Root((Learning))\n"
        "    Memory[Memory]:::focus\n"
        "      Recall\n"
        "classDef focus fill:#1f77b4,color:#fff\n"
        "class Root focus;\n"
    )
    ok, cleaned_mindmap, error = mindmap.validate_payload(dirty_mindmap)
    assert ok is True, error
    assert "classDef" not in cleaned_mindmap
    assert "class Root" not in cleaned_mindmap
    assert ":::focus" not in cleaned_mindmap
    assert "Memory[Memory]" in cleaned_mindmap

    mermaid = registry.get("mermaid")
    assert mermaid is not None
    ok, cleaned_mermaid, error = mermaid.validate_payload(dirty_mindmap)
    assert ok is True, error
    assert cleaned_mermaid == cleaned_mindmap

    keyword_label_mindmap = (
        "mindmap\n"
        "  root((CSS Vocabulary))\n"
        "    classDef syntax\n"
        "    linkStyle syntax\n"
        "    style Node color: red\n"
        "    classDef CSS fill:red\n"
        "    Other"
    )
    ok, kept_mindmap, error = mindmap.validate_payload(keyword_label_mindmap)
    assert ok is True, error
    assert kept_mindmap == keyword_label_mindmap
    ok, kept_mermaid_mindmap, error = mermaid.validate_payload(keyword_label_mindmap)
    assert ok is True, error
    assert kept_mermaid_mindmap == keyword_label_mindmap

    styled_flowchart = (
        "flowchart TD\n  A[Start]:::primary --> B[Done]\nclassDef primary fill:#1f77b4"
    )
    ok, kept_flowchart, error = mermaid.validate_payload(styled_flowchart)
    assert ok is True, error
    assert kept_flowchart == styled_flowchart

    html = registry.get("html")
    assert html is not None
    ok, _, error = html.validate_payload("<div>Not a complete lab</div>")
    assert ok is False
    assert "complete document" in error
    ok, _, error = html.validate_payload(
        '<!doctype html><html><head><meta name="viewport" content="width=device-width">'
        '</head><body><label>Value <input></label><button id="reset">Reset</button>'
        "<script>document.querySelector('#reset').onclick=()=>{};</script></body></html>"
    )
    assert ok is True, error


def test_visualize_request_contract_accepts_mindmap() -> None:
    from deeptutor.runtime.request_contracts import validate_visualize_request_config

    config = validate_visualize_request_config({"render_mode": "mindmap"})

    assert config.render_mode == "mindmap"


@pytest.mark.asyncio
async def test_submit_tool_validates_and_commits_geogebra_envelope(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    registry.install_bundled("geogebra")
    context = UnifiedContext(user_message="Construct a perpendicular bisector")
    tool = SubmitVisualizationTool()

    invalid = await tool.execute(
        _visualize_context=context,
        _visualizer_registry=registry,
        _requested_visualizer="geogebra",
        visualizer="geogebra",
        payload='{"app_name":"geometry","commands":["A=(0,0)"]}',
    )
    assert invalid.success is False
    assert "at least two" in invalid.content

    missing_view = await tool.execute(
        _visualize_context=context,
        _visualizer_registry=registry,
        _requested_visualizer="geogebra",
        visualizer="geogebra",
        payload=json.dumps({"app_name": "geometry", "commands": ["A=(0,0)", "B=(4,0)"]}),
    )
    assert missing_view.success is False
    assert "coordinate bounds is required" in missing_view.content

    accepted = await tool.execute(
        _visualize_context=context,
        _visualizer_registry=registry,
        _requested_visualizer="geogebra",
        visualizer="geogebra",
        payload=json.dumps(
            {
                "app_name": "geometry",
                "commands": [
                    "A=(0,0)",
                    "B=(4,0)",
                    "s=Segment(A,B)",
                    "SetLabelMode(s,1)",
                ],
                "view": {"x_min": -2, "x_max": 6, "y_min": -3, "y_max": 3},
            }
        ),
        title="Perpendicular bisector",
        description="Drag A or B to explore the construction.",
        alt_text="A segment with two draggable endpoints.",
    )
    assert accepted.success is True
    assert accepted.terminate_turn is True
    assert invalid.terminate_turn is False
    assert missing_view.terminate_turn is False
    envelope = context.metadata[VISUALIZATION_RESULT_KEY]
    assert envelope["renderer"]["native_renderer"] == "geogebra"
    # The validator canonicalizes English command calls to GeoGebra's bracket
    # syntax before the frontend ever receives them.
    assert envelope["payload"]["data"]["commands"][-2:] == [
        "s=Segment[A,B]",
        "SetLabelMode[s,1]",
    ]


def test_prompt_catalog_states_the_general_rules_once(tmp_path: Path) -> None:
    from deeptutor.visualizers.builtin import GENERAL_VISUALIZER_RULES

    registry = _registry(tmp_path)
    registry.install_bundled("geogebra")
    registry.install_archive(_plugin_zip(tmp_path / "number-line.zip"))

    auto = registry.prompt_catalog("auto")
    # Six built-in types are listed; the shared rules appear once, first.
    assert auto.count("Rules:\n") >= 6
    assert auto.count(GENERAL_VISUALIZER_RULES) == 1
    assert auto.index(GENERAL_VISUALIZER_RULES) < auto.index("### ")
    # The catalog also lists the user plugin, so the heading must not bind it.
    assert "### number_line" in auto
    assert "General rules for every built-in type:\n" in auto
    for plugin in registry.agentic():
        assert GENERAL_VISUALIZER_RULES not in plugin.manifest.prompt

    single = registry.prompt_catalog("svg")
    assert single.count(GENERAL_VISUALIZER_RULES) == 1
    assert "<svg>" in single

    # A user plugin on its own never carried the built-in rules.
    assert GENERAL_VISUALIZER_RULES not in registry.prompt_catalog("number_line")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "handler",
    [
        "quiz.onsubmit = (event) => { event.preventDefault(); grade(); };",
        "quiz.addEventListener('submit', grade);",
        "const form = document.getElementById('quiz'); form.addEventListener('submit', grade);",
        'let form = document.querySelector("#quiz"); form.onsubmit = grade;',
    ],
)
async def test_html_quiz_retries_without_form_submission(tmp_path: Path, handler: str) -> None:
    registry = _registry(tmp_path)
    context = UnifiedContext(user_message="Make a quiz")
    tool = SubmitVisualizationTool()

    async def submit(button_type: str, script: str) -> ToolResult:
        return await tool.execute(
            _visualize_context=context,
            _visualizer_registry=registry,
            visualizer="html",
            payload=(
                '<!doctype html><html><head><meta name="viewport" content="width=device-width">'
                '</head><body><form id="quiz"><label>Answer <input></label>'
                f'<button id="check" type="{button_type}">Check</button>'
                '<button type="reset">Reset</button></form><output id="score"></output>'
                '<script>function grade() { score.textContent = "Graded"; }'
                f"{script}</script></body></html>"
            ),
        )

    rejected = await submit("submit", handler)
    assert not rejected.success
    assert 'type="button"' in rejected.content
    assert VISUALIZATION_RESULT_KEY not in context.metadata

    accepted = await submit(
        "button", "quiz.onsubmit = e => e.preventDefault(); check.onclick = grade;"
    )
    assert accepted.success
    assert VISUALIZATION_RESULT_KEY in context.metadata
