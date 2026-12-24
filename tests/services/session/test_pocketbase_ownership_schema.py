from copy import deepcopy
from unittest.mock import Mock

import pytest

from deeptutor.services.session.pocketbase_ownership_schema import add_ownership_relations


def _client():
    records = {
        name: {
            "id": f"{name}_id",
            "name": name,
            "schema": [{"id": "existing", "name": "session_id", "type": "text"}],
            "indexes": [f"CREATE INDEX custom_{name} ON {name} (session_id)"],
            "listRule": "user_id = @request.auth.id",
            "viewRule": None,
        }
        for name in ("sessions", "messages", "turns", "turn_events")
    }
    client = Mock()
    client.send.side_effect = lambda path, options: deepcopy(records[path.rsplit("/", 1)[-1]])

    def update(collection_id, changes):
        record = next(item for item in records.values() if item["id"] == collection_id)
        record.update(deepcopy(changes))

    client.collections.update.side_effect = update
    return client, records


def test_adds_optional_relations_without_changing_existing_schema_or_records():
    client, records = _client()
    original = deepcopy(records)

    add_ownership_relations(client)

    for name, field_name, target in (
        ("messages", "session_ref", "sessions_id"),
        ("turns", "session_ref", "sessions_id"),
        ("turn_events", "turn_ref", "turns_id"),
    ):
        assert records[name]["schema"][:-1] == original[name]["schema"]
        assert records[name]["schema"][-1] == {
            "name": field_name,
            "type": "relation",
            "required": False,
            "options": {
                "collectionId": target,
                "cascadeDelete": False,
                "minSelect": 0,
                "maxSelect": 1,
            },
        }
        assert {k: v for k, v in records[name].items() if k != "schema"} == {
            k: v for k, v in original[name].items() if k != "schema"
        }
    assert records["sessions"] == original["sessions"]
    assert client.send.call_count == 4
    assert [call[0] for call in client.mock_calls[:4]] == ["send"] * 4
    assert all(
        set(call.args[1]) == {"schema", "indexes"}
        for call in client.collections.update.call_args_list
    )
    client.collection.assert_not_called()


def test_repeating_operation_preserves_existing_relations_without_updates():
    client, records = _client()
    add_ownership_relations(client)
    for name in ("messages", "turns", "turn_events"):
        records[name]["schema"][-1].update({"id": f"{name}_relation", "system": False})
    after_first = deepcopy(records)
    client.collections.update.reset_mock()

    add_ownership_relations(client)

    assert records == after_first
    client.collections.update.assert_not_called()


def test_repeating_operation_accepts_pocketbase_022_display_fields_default():
    client, records = _client()
    add_ownership_relations(client)
    for name in ("messages", "turns", "turn_events"):
        field = records[name]["schema"][-1]
        field.update({"id": f"{name}_relation", "system": False, "presentable": False})
        field["options"]["displayFields"] = None
    after_first = deepcopy(records)
    client.collections.update.reset_mock()

    add_ownership_relations(client)

    assert records == after_first
    client.collections.update.assert_not_called()


@pytest.mark.parametrize(
    ("change", "value"),
    [
        ("type", "text"),
        ("required", True),
        ("collectionId", "other_id"),
        ("cascadeDelete", True),
        ("minSelect", 1),
        ("maxSelect", 2),
        ("unique", True),
        ("system", True),
        ("hidden", True),
        ("minSelect", False),
        ("displayFields", []),
        ("unexpectedOption", None),
    ],
)
def test_conflicting_last_relation_rejects_all_updates(change, value):
    client, records = _client()
    field = {
        "id": "already_there",
        "name": "turn_ref",
        "type": "relation",
        "required": False,
        "options": {
            "collectionId": "turns_id",
            "cascadeDelete": False,
            "minSelect": 0,
            "maxSelect": 1,
            "displayFields": None,
        },
    }
    if change in field["options"] or change in ("displayFields", "unexpectedOption"):
        field["options"][change] = value
    else:
        field[change] = value
    records["turn_events"]["schema"].append(field)
    before = deepcopy(records)

    with pytest.raises(ValueError, match="turn_events.turn_ref"):
        add_ownership_relations(client)

    assert records == before
    assert client.send.call_count == 4
    client.collections.update.assert_not_called()
    client.collection.assert_not_called()


@pytest.mark.parametrize("problem", ["collection_id", "field_id", "field_name", "missing_schema"])
def test_invalid_schema_preflight_rejects_before_updating(problem):
    client, records = _client()
    if problem == "collection_id":
        records["turn_events"]["id"] = records["turns"]["id"]
    elif problem == "field_id":
        records["turn_events"]["schema"].append({"id": "existing", "name": "another"})
    elif problem == "field_name":
        records["turn_events"]["schema"].append({"id": "another", "name": "session_id"})
    else:
        del records["turn_events"]["schema"]
    before = deepcopy(records)

    with pytest.raises(ValueError):
        add_ownership_relations(client)

    assert records == before
    assert client.send.call_count == 4
    client.collections.update.assert_not_called()
    client.collection.assert_not_called()


def test_case_insensitive_relation_name_collision_prevents_all_updates():
    client, records = _client()
    records["turn_events"]["schema"].append({"id": "other", "name": "TURN_REF", "type": "text"})
    before = deepcopy(records)

    with pytest.raises(ValueError, match="turn_events.turn_ref"):
        add_ownership_relations(client)

    assert records == before
    client.collections.update.assert_not_called()


def test_partial_migration_can_be_retried_without_rewriting_completed_collection():
    client, records = _client()
    update = client.collections.update.side_effect
    attempts = []

    def fail_second(collection_id, changes):
        attempts.append(collection_id)
        if len(attempts) == 2:
            raise RuntimeError("connection interrupted")
        update(collection_id, changes)
        records["messages"]["schema"][-1]["id"] = "generated_by_server"

    client.collections.update.side_effect = fail_second
    with pytest.raises(RuntimeError, match="connection interrupted"):
        add_ownership_relations(client)
    assert attempts == ["messages_id", "turns_id"]
    completed = deepcopy(records["messages"])
    assert len(records["turns"]["schema"]) == 1
    assert len(records["turn_events"]["schema"]) == 1

    client.collections.update.reset_mock()
    client.collections.update.side_effect = update
    add_ownership_relations(client)

    assert records["messages"] == completed
    assert [call.args[0] for call in client.collections.update.call_args_list] == [
        "turns_id",
        "turn_events_id",
    ]
    client.collection.assert_not_called()


def test_retry_after_lost_update_response_keeps_accepted_field():
    client, records = _client()
    update = client.collections.update.side_effect

    def accepted_then_disconnected(collection_id, changes):
        update(collection_id, changes)
        records["messages"]["schema"][-1]["id"] = "server_assigned"
        raise RuntimeError("response lost")

    client.collections.update.side_effect = accepted_then_disconnected
    with pytest.raises(RuntimeError, match="response lost"):
        add_ownership_relations(client)
    accepted = deepcopy(records["messages"])

    client.collections.update.reset_mock()
    client.collections.update.side_effect = update
    add_ownership_relations(client)

    assert records["messages"] == accepted
    assert [call.args[0] for call in client.collections.update.call_args_list] == [
        "turns_id",
        "turn_events_id",
    ]
    client.collection.assert_not_called()


def test_missing_collection_propagates_failure_without_updates():
    client, records = _client()
    del records["turn_events"]
    before = deepcopy(records)

    with pytest.raises(KeyError):
        add_ownership_relations(client)

    assert records == before
    client.collections.update.assert_not_called()
    client.collection.assert_not_called()
