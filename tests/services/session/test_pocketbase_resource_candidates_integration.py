"""Exercise the resource reader hook on a disposable PocketBase 0.22.46."""

import ast
import json
from pathlib import Path
import shutil

import pytest

from deeptutor.services.session.pocketbase_ownership_schema import add_ownership_relations
from deeptutor.services.session.pocketbase_resource_candidates import read_resource_candidates
from deeptutor.services.session.resources import collect_resources
from tests.services.session.test_pocketbase_atomic_turn_integration import _record, serve_pocketbase

_ROUTE = "/api/deeptutor/ownership/v1/resource-candidates"


@pytest.fixture
def reader_pocketbase(tmp_path):
    hooks = tmp_path / "reader_hooks"
    hooks.mkdir()
    root = Path(__file__).resolve().parents[3]
    shutil.copy2(root / "scripts/pocketbase/pb_hooks/resource_candidates.pb.js", hooks)
    # Intentionally isolate the reader from the writer: the fixture must be able
    # to construct unverified prior rows and inconsistent links for read parity.
    (hooks / "ownership.js").write_text(
        'exports.assertReady = (tx) => tx.findCollectionByNameOrId("turn_events");',
        encoding="utf-8",
    )
    server_root = tmp_path / "server"
    server_root.mkdir()
    yield from serve_pocketbase(server_root, deployment_hooks=hooks)


def _install_reader_schema(http, client):
    root = Path(__file__).resolve().parents[3]
    syntax = ast.parse((root / "scripts/pb_setup.py").read_text(encoding="utf-8"))
    schemas = next(
        ast.literal_eval(node.value)
        for node in ast.walk(syntax)
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "collections"
    )
    schemas[0]["schema"].append({"name": "resource_ownership_version", "type": "number"})
    for schema in schemas[:4]:
        for field in schema["schema"]:
            if field["type"] == "json":
                field.setdefault("options", {"maxSize": 1024 * 1024})
        response = http.post("/api/collections", json=schema)
        assert response.status_code == 200, response.text
    add_ownership_relations(client)


def test_real_resource_candidate_hook_projects_only_verified_assistant_rows(reader_pocketbase):
    from pocketbase import PocketBase

    http, _ = reader_pocketbase
    scope = {"user_id": "account", "workspace_id": "alpha"}
    assert http.post(_ROUTE, json=scope, headers={"Authorization": ""}).status_code == 401
    assert http.post(_ROUTE, json={"user_id": "account"}).status_code == 400
    assert http.post(_ROUTE, json=scope).status_code == 503

    client = PocketBase(str(http.base_url), trust_env=False)
    client.auth_store.save(http.headers["Authorization"])
    try:
        _install_reader_schema(http, client)

        def session(prefs, **changes):
            return _record(
                http,
                "sessions",
                **{
                    "session_id": "shared",
                    "title": "Lesson",
                    "user_id": "account",
                    "resource_ownership_version": 1,
                    "preferences_json": prefs,
                    **changes,
                },
            )

        def message(parent, **changes):
            return _record(
                http,
                "messages",
                **{
                    "session_ref": parent["id"],
                    "session_id": parent["session_id"],
                    "role": "assistant",
                    "msg_created_at": 1712345678.125,
                    **changes,
                },
            )

        def turn(parent, assistant, name):
            return _record(
                http,
                "turns",
                session_ref=parent["id"],
                session_id=parent["session_id"],
                assistant_message_id=assistant["id"],
                turn_id=name,
                status="done",
            )

        svg = {"render_type": "svg", "payload": {"data": "<svg/>"}}

        def event(parent, name, seq, **changes):
            return _record(
                http,
                "turn_events",
                **{
                    "session_id": parent["session_id"],
                    "turn_id": name["turn_id"],
                    "turn_ref": name["id"],
                    "seq": seq,
                    "type": "result",
                    "source": "visualize",
                    "metadata_json": svg,
                    **changes,
                },
            )

        parent = session({"workspace_id": "alpha"})
        other = session({"workspace_id": "alpha"}, user_id="another")
        assistant = message(
            parent,
            attachments_json=[
                "malformed item",
                {"filename": "uploaded.txt", "generated": "true"},
                {"filename": "worksheet.txt", "generated": True, "url": "/files/workspace-items/w"},
            ],
        )
        native = turn(parent, assistant, "native-turn")
        event(parent, native, 1)
        event(parent, native, 2)  # duplicate logical output, not a duplicate event row
        event(parent, native, 3, type="thinking")
        event(parent, native, 4, turn_ref="")
        event(parent, native, 5, session_id="not-shared")
        event(parent, native, 6, turn_id="different-textual-turn")
        event(parent, native, 7, type="tool_result", metadata_json="malformed tool metadata")
        event(parent, native, 8, type="tool_result", metadata_json={"tool": "ordinary"})
        event(
            parent,
            native,
            9,
            type="tool_result",
            metadata_json={
                "tool": "geogebra_analysis",
                "tool_metadata": {"final_ggb_commands": ["A = (1, 2)"]},
            },
        )
        event(parent, turn(parent, message(other), "wrong-assistant"), 1)
        event(parent, turn(parent, message(parent, role="user"), "wrong-role"), 1)
        event(parent, turn(parent, message(parent, session_id="not-shared"), "wrong-legacy-id"), 1)
        message(parent, attachments_json=[{"generated": True}])  # unlinked
        string_flag = message(parent, attachments_json=[{"generated": "true"}])
        turn(parent, string_flag, "string-flag")

        hidden = (
            other,
            session({"workspace_id": "beta"}),
            session({"workspace_id": "alpha"}, deleted_at=1),
            session({"workspace_id": "alpha"}, resource_ownership_version=0),
            session({"workspace_id": "alpha"}, session_id="imported_hidden"),
        )
        for index, session_row in enumerate(hidden):
            hidden_turn = turn(session_row, message(session_row), f"hidden-{index}")
            event(session_row, hidden_turn, 1, metadata_json={"sentinel": f"hidden-{index}"})

        rows = read_resource_candidates(client, **scope)
        assert rows == read_resource_candidates(client, **scope, session_id="shared")
        assert read_resource_candidates(client, **scope, session_id="missing") == []
        assert len(rows) == 4
        assert [row.get("seq") for row in rows] == [1, 2, 9, None]
        for row in rows:
            assert row["session_id"] == "shared"
            assert row["session_title"] == "Lesson"
            assert row["message_id"] == assistant["id"]
            assert row["turn_id"] == "native-turn"
            assert row["message_timestamp"] == 1712345678.125
            assert row["turn_timestamp"] is None
        assert json.loads(rows[0]["metadata"]) == svg
        assert {resource.subtype for resource in collect_resources(rows).values()} == {
            "svg",
            "txt",
            "geogebra",
        }

        for index, prefs in enumerate(({}, {"workspace_id": None}, {"workspace_id": ""}, [])):
            session_row = session(prefs, session_id=f"default-{index}")
            event(session_row, turn(session_row, message(session_row), f"default-{index}"), 1)
        assert {
            row["session_id"]
            for row in read_resource_candidates(client, **{**scope, "workspace_id": ""})
        } == {"default-0", "default-1", "default-2"}

        response = http.patch(
            f"/api/collections/sessions/records/{parent['id']}", json={"deleted_at": 1}
        )
        response.raise_for_status()
        assert read_resource_candidates(client, **scope) == []
    finally:
        client.http_client.close()
