import sqlite3
from unittest.mock import Mock

import pytest

from scripts import pb_setup


def test_existing_turn_index_migrates_once_and_only_constrains_linked_answers(monkeypatch):
    client = Mock()
    client.collections.get_full_list.return_value = []
    client.collection.return_value.get_full_list.return_value = []
    collect = Mock()
    monkeypatch.setattr(pb_setup, "_require_env", lambda: None)
    monkeypatch.setattr(pb_setup, "_get_client", lambda: client)
    monkeypatch.setattr(pb_setup, "_create_if_missing", collect)
    pb_setup.main()
    schema = next(call.args[2] for call in collect.call_args_list if call.args[1] == "turns")
    custom = "CREATE INDEX custom_status ON turns (status)"
    legacy = "CREATE UNIQUE INDEX `idx_turns_assistant_message` ON `turns` (`assistant_message_id`)"
    record = {"id": "turns", "schema": schema["schema"], "indexes": [custom, legacy]}
    client.send.return_value = record
    client.collections.update.side_effect = lambda _, changes: record.update(changes)

    pb_setup._sync_existing_collection(client, schema)
    pb_setup._sync_existing_collection(client, schema)
    client.collections.update.assert_called_once()
    assert custom in record["indexes"]
    with sqlite3.connect(":memory:") as database:
        database.execute("CREATE TABLE turns (session_id, turn_id, status, assistant_message_id)")
        for definition in record["indexes"]:
            database.execute(definition)
        database.execute("INSERT INTO turns VALUES ('a', 'first', 'failed', '')")
        database.execute("INSERT INTO turns VALUES ('b', 'second', 'running', '')")
        database.execute("UPDATE turns SET assistant_message_id = 'answer' WHERE session_id = 'a'")
        with pytest.raises(sqlite3.IntegrityError, match="assistant_message_id"):
            database.execute(
                "UPDATE turns SET assistant_message_id = 'answer' WHERE session_id = 'b'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="session_id"):
            database.execute("INSERT INTO turns VALUES ('b', 'third', 'waiting_input', '')")
