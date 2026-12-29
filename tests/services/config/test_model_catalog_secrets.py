from __future__ import annotations

from copy import deepcopy

from deeptutor.services.config.model_catalog import (
    CATALOG_SECRET_MASK,
    ModelCatalogService,
    redact_catalog_secrets,
    restore_catalog_secrets,
)


def _catalog() -> dict:
    return {
        "version": 1,
        "services": {
            "llm": {
                "profiles": [
                    {
                        "id": "profile-a",
                        "name": "A",
                        "api_key": "sk-secret-a",
                        "extra_headers": {
                            "Authorization": "Bearer secret",
                            "X-Tenant": "tenant-secret",
                        },
                    },
                    {
                        "id": "profile-b",
                        "name": "B",
                        "api_key": "sk-secret-b",
                        "extra_headers": '{"Authorization":"Bearer secret"}',
                    },
                ]
            }
        },
    }


def test_redact_catalog_secrets_masks_credentials_without_mutating_source() -> None:
    catalog = _catalog()

    redacted = redact_catalog_secrets(catalog)

    first, second = redacted["services"]["llm"]["profiles"]
    assert first["api_key"] == CATALOG_SECRET_MASK
    assert first["extra_headers"] == {
        "Authorization": CATALOG_SECRET_MASK,
        "X-Tenant": CATALOG_SECRET_MASK,
    }
    assert second["extra_headers"] == CATALOG_SECRET_MASK
    assert catalog["services"]["llm"]["profiles"][0]["api_key"] == "sk-secret-a"


def test_restore_catalog_secrets_matches_profiles_by_id_after_reorder() -> None:
    current = _catalog()
    proposed = redact_catalog_secrets(current)
    proposed["services"]["llm"]["profiles"].reverse()
    proposed["services"]["llm"]["profiles"][0]["name"] = "Renamed B"
    proposed["services"]["llm"]["profiles"][1]["api_key"] = "sk-replaced-a"

    restored = restore_catalog_secrets(proposed, current)

    first, second = restored["services"]["llm"]["profiles"]
    assert first["id"] == "profile-b"
    assert first["api_key"] == "sk-secret-b"
    assert first["extra_headers"] == '{"Authorization":"Bearer secret"}'
    assert first["name"] == "Renamed B"
    assert second["api_key"] == "sk-replaced-a"
    assert second["extra_headers"]["Authorization"] == "Bearer secret"


def test_restore_catalog_secrets_keeps_explicit_clear() -> None:
    current = _catalog()
    proposed = redact_catalog_secrets(current)
    proposed["services"]["llm"]["profiles"][0]["api_key"] = ""

    restored = restore_catalog_secrets(proposed, current)

    assert restored["services"]["llm"]["profiles"][0]["api_key"] == ""


def _own_key_edit(ref: dict) -> tuple[dict, dict]:
    """A profile that used *ref* and now asks for its own copy of that key."""
    current = _catalog()
    current["connections"] = [
        {"id": "conn", "api_key": "sk-shared", "extra_headers": {"X-Org": "org-secret"}}
    ]
    current["services"]["llm"]["profiles"].append(
        {"id": "borrower", "api_key": "", "extra_headers": {}, "provider_ref": ref}
    )
    proposed = redact_catalog_secrets(current)
    profile = proposed["services"]["llm"]["profiles"][-1]
    profile.pop("provider_ref")
    profile.update(
        api_key=CATALOG_SECRET_MASK,
        extra_headers={"X-Org": CATALOG_SECRET_MASK},
        credentials_from=ref,
    )
    return current, proposed


def test_profile_taking_its_own_credentials_copies_the_shared_key() -> None:
    current, proposed = _own_key_edit({"connection_id": "conn"})

    profile = restore_catalog_secrets(proposed, current)["services"]["llm"]["profiles"][-1]

    assert profile["api_key"] == "sk-shared"
    assert profile["extra_headers"] == {"X-Org": "org-secret"}
    assert "credentials_from" not in profile


def test_own_credentials_wait_for_the_catalog_that_knows_the_provider() -> None:
    current, proposed = _own_key_edit({"connection_id": "conn"})
    stored_draft = deepcopy(current)
    stored_draft["connections"] = []

    waiting = restore_catalog_secrets(proposed, stored_draft)
    profile = restore_catalog_secrets(waiting, current)["services"]["llm"]["profiles"][-1]

    assert waiting["services"]["llm"]["profiles"][-1]["api_key"] == CATALOG_SECRET_MASK
    assert profile["api_key"] == "sk-shared"


def test_a_key_typed_while_leaving_the_shared_provider_is_kept() -> None:
    current, proposed = _own_key_edit({"service": "llm", "profile_id": "profile-a"})
    proposed["services"]["llm"]["profiles"][-1]["api_key"] = "sk-typed"

    profile = restore_catalog_secrets(proposed, current)["services"]["llm"]["profiles"][-1]

    assert profile["api_key"] == "sk-typed"


def test_a_missing_source_never_stores_the_placeholder(tmp_path) -> None:
    current, proposed = _own_key_edit({"connection_id": "conn"})
    current["connections"] = []
    proposed["connections"] = []

    saved = ModelCatalogService(tmp_path / "catalog.json").save(
        restore_catalog_secrets(proposed, current)
    )

    profile = saved["services"]["llm"]["profiles"][-1]
    assert (profile["api_key"], profile["extra_headers"]) == ("", {})
    assert "credentials_from" not in profile
