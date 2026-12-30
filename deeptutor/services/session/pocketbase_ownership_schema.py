"""Explicit, additive PocketBase 0.22 ownership schema operation.

This does not bind existing records or enable ownership-based reads. The caller
must supply an authenticated client and coordinate schema changes externally.
"""

_RELATIONS = (
    ("messages", "session_ref", "sessions"),
    ("turns", "session_ref", "sessions"),
    ("turn_events", "turn_ref", "turns"),
)


def add_ownership_relations(client) -> None:
    """Append optional, single-value, non-cascading ownership relations.

    This operation is explicit and does not connect to or discover a server.
    Updates are per collection, not a transaction across collections.
    """
    records = {
        name: client.send(f"/api/collections/{name}", {"method": "GET"})
        for name in ("sessions", "messages", "turns", "turn_events")
    }
    collection_ids = set()
    for name, record in records.items():
        if (
            not isinstance(record, dict)
            or record.get("name") != name
            or not isinstance(record.get("id"), str)
            or not record["id"]
            or not isinstance(record.get("schema"), list)
            or not isinstance(record.get("indexes"), list)
        ):
            raise ValueError(f"Invalid collection schema: {name}")
        if record["id"] in collection_ids:
            raise ValueError(f"Duplicate collection ID: {record['id']}")
        collection_ids.add(record["id"])
        field_ids = set()
        field_names = set()
        for item in record["schema"]:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or not item["id"]
                or not isinstance(item.get("name"), str)
                or not item["name"]
                or item["id"] in field_ids
                or item["name"].casefold() in field_names
            ):
                raise ValueError(f"Invalid or duplicate field in {name}")
            field_ids.add(item["id"])
            field_names.add(item["name"].casefold())

    pending = []
    for name, field_name, parent in _RELATIONS:
        record = records[name]
        field = {
            "name": field_name,
            "type": "relation",
            "required": False,
            "options": {
                "collectionId": records[parent]["id"],
                "cascadeDelete": False,
                "minSelect": 0,
                "maxSelect": 1,
            },
        }
        existing = next(
            (item for item in record["schema"] if item["name"].casefold() == field_name), None
        )
        if existing is not None:
            options = existing.get("options")
            # PocketBase 0.22 returns its default displayFields as null.
            if (
                existing["name"] != field_name
                or existing.get("type") != "relation"
                or existing.get("required") is not False
                or any(
                    existing.get(key, False) is not False for key in ("system", "unique", "hidden")
                )
                or not isinstance(options, dict)
                or set(options) - {"displayFields"} != set(field["options"])
                or ("displayFields" in options and options["displayFields"] is not None)
                or any(
                    type(options[key]) is not type(value) or options[key] != value
                    for key, value in field["options"].items()
                )
            ):
                raise ValueError(f"Conflicting field {name}.{field_name}")
            continue
        pending.append((record, field))

    for record, field in pending:
        client.collections.update(
            record["id"],
            {"schema": [*record["schema"], field], "indexes": record["indexes"]},
        )
