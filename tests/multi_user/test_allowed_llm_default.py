"""The default model an account's picker shows must match the one the turn path uses.

An account is often granted a model that is not the deployment's active model.
The option list used to leave every entry unflagged in that case, so the chat
composer fell back to "Select model" while the turn path already pinned the
first granted model — the user had to pick a model the server had chosen
anyway (#2438). Conversely, when the account *does* hold the active model, the
turn path must pin that active default instead of the first granted model.
"""

from types import SimpleNamespace

import pytest

from deeptutor.multi_user import model_access
from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.multi_user.models import CurrentUser, UserScope

SHARED_PROFILE = "llm-profile-shared"
LOCAL_PROFILE = "llm-profile-local"


def make_user(tmp_path):
    return CurrentUser(
        id="u_alice",
        username="alice",
        role="user",
        scope=UserScope(kind="user", user_id="u_alice", root=tmp_path / "u_alice"),
    )


def _profile(profile_id: str, model_ids: list[str]) -> dict:
    return {
        "id": profile_id,
        "name": profile_id,
        "binding": "openai",
        "models": [
            {"id": model_id, "name": model_id, "model": f"model-{model_id}"}
            for model_id in model_ids
        ],
    }


def _catalog(*, active: tuple[str, str], profiles: list[dict]) -> dict:
    return {
        "services": {
            "llm": {
                "active_profile_id": active[0],
                "active_model_id": active[1],
                "profiles": profiles,
            }
        }
    }


def _grant(*pairs: tuple[str, list[str]]):
    return lambda _user_id=None: {
        "models": {
            "llm": [
                {"profile_id": profile_id, "model_ids": list(model_ids)}
                for profile_id, model_ids in pairs
            ]
        }
    }


def _run(tmp_path, monkeypatch, catalog, grant):
    monkeypatch.setattr(model_access, "admin_catalog", lambda: catalog)
    monkeypatch.setattr(model_access, "load_grant", grant)
    token = set_current_user(make_user(tmp_path))
    try:
        return model_access.allowed_llm_options()
    finally:
        reset_current_user(token)


def test_granted_model_becomes_the_default_when_the_active_one_is_not_granted(
    tmp_path, monkeypatch
):
    """The picker defaults to the model the turn path pins, not to nothing."""
    allowed = _run(
        tmp_path,
        monkeypatch,
        _catalog(
            active=(SHARED_PROFILE, "m-other"),
            profiles=[_profile(SHARED_PROFILE, ["m-other"]), _profile(LOCAL_PROFILE, ["m-one"])],
        ),
        _grant((LOCAL_PROFILE, ["m-one"])),
    )

    assert [(option["model_id"], option["is_active_default"]) for option in allowed["options"]] == [
        ("m-one", True)
    ]
    assert allowed["active"] == {"profile_id": LOCAL_PROFILE, "model_id": "m-one"}


def test_the_active_model_still_wins_when_the_account_holds_it(tmp_path, monkeypatch):
    """A granted active model keeps the default; the fallback must not reorder it."""
    allowed = _run(
        tmp_path,
        monkeypatch,
        _catalog(
            active=(SHARED_PROFILE, "m-second"),
            profiles=[_profile(SHARED_PROFILE, ["m-first", "m-second"])],
        ),
        _grant((SHARED_PROFILE, ["m-first", "m-second"])),
    )

    assert [(option["model_id"], option["is_active_default"]) for option in allowed["options"]] == [
        ("m-first", False),
        ("m-second", True),
    ]
    assert allowed["active"] == {"profile_id": SHARED_PROFILE, "model_id": "m-second"}


def test_an_account_without_usable_models_keeps_no_default(tmp_path, monkeypatch):
    """The fallback only picks among usable options, so the lock still shows nothing."""
    allowed = _run(
        tmp_path,
        monkeypatch,
        _catalog(
            active=(SHARED_PROFILE, "m-other"),
            profiles=[_profile(SHARED_PROFILE, ["m-other"]), _profile(LOCAL_PROFILE, ["m-gone"])],
        ),
        _grant((LOCAL_PROFILE, ["m-missing"])),
    )

    assert allowed["options"] == []
    assert allowed["active"] is None


def test_non_admin_allowed_llm_options_includes_reasoning_control(tmp_path, monkeypatch):
    """Non-admin /api/settings/llm-options options must carry backend reasoning_control too."""
    catalog = _catalog(
        active=(SHARED_PROFILE, "m-ds"),
        profiles=[
            {
                "id": SHARED_PROFILE,
                "name": "DeepSeek",
                "binding": "deepseek",
                "models": [
                    {"id": "m-ds", "name": "DeepSeek Reasoner", "model": "deepseek-reasoner"},
                    {
                        "id": "m-chat",
                        "name": "DeepSeek Chat",
                        "model": "deepseek-chat",
                        "reasoning_effort": "high",
                    },
                    {
                        "id": "m-codex",
                        "name": "Custom Levels",
                        "model": "gpt-5.3-codex",
                        "codex_supported_reasoning_levels": ["low", "high"],
                    },
                ],
            }
        ],
    )
    allowed = _run(
        tmp_path,
        monkeypatch,
        catalog,
        _grant((SHARED_PROFILE, ["m-ds", "m-chat", "m-codex"])),
    )
    by_id = {opt["model_id"]: opt for opt in allowed["options"]}
    # No declared levels or unset effort → keys are omitted, never emitted as null (#2845, #3053).
    assert "supported_reasoning_efforts" not in by_id["m-ds"]
    assert "reasoning_effort" not in by_id["m-ds"]
    assert "supported_reasoning_efforts" not in by_id["m-chat"]
    assert by_id["m-chat"]["reasoning_effort"] == "high"
    assert by_id["m-codex"]["supported_reasoning_efforts"] == ["low", "high"]
    assert by_id["m-ds"]["reasoning_control"] == {
        "mode": "toggle",
        "off_value": "minimal",
        "on_value": "high",
        "default_on": True,
    }
    assert by_id["m-chat"]["reasoning_control"] == {
        "mode": "toggle",
        "off_value": "minimal",
        "on_value": "high",
        "default_on": True,
    }
    assert by_id["m-codex"]["reasoning_control"] == {
        "mode": "levels",
        "levels": ["low", "high"],
    }


def test_disabled_provider_hides_granted_model_without_removing_the_grant(tmp_path, monkeypatch):
    profile = _profile(SHARED_PROFILE, ["m-one"])
    profile["provider_ref"] = {"connection_id": "account"}
    catalog = _catalog(active=(SHARED_PROFILE, "m-one"), profiles=[profile])
    catalog["connections"] = [
        {
            "id": "account",
            "name": "Account",
            "provider": "openai",
            "api_key": "secret",
            "base_url": "",
            "enabled": False,
        }
    ]
    grant = _grant((SHARED_PROFILE, ["m-one"]))
    monkeypatch.setattr(model_access, "admin_catalog", lambda: catalog)
    monkeypatch.setattr(model_access, "load_grant", grant)
    token = set_current_user(make_user(tmp_path))
    try:
        assert model_access.redacted_model_access()["llm"] == []
        allowed = model_access.allowed_llm_options()
        assert allowed["options"] == []
        assert allowed["active"] is None
        assert model_access.has_capability_access("llm") is False
        with pytest.raises(PermissionError):
            model_access.apply_allowed_llm_selection(
                {"profile_id": SHARED_PROFILE, "model_id": "m-one"}
            )
        # The grant itself is kept so re-enabling the provider restores access.
        assert grant()["models"]["llm"] == [{"profile_id": SHARED_PROFILE, "model_ids": ["m-one"]}]
    finally:
        reset_current_user(token)


def test_granted_model_with_enabled_override_stays_accessible_on_disabled_profile(
    tmp_path, monkeypatch
):
    profile = _profile(SHARED_PROFILE, ["m-disabled", "m-enabled"])
    profile["provider_ref"] = {"connection_id": "acct-disabled"}
    profile["models"][1]["provider_ref"] = {"connection_id": "acct-enabled", "binding": "openai"}
    catalog = _catalog(active=(SHARED_PROFILE, "m-enabled"), profiles=[profile])
    catalog["connections"] = [
        {
            "id": "acct-disabled",
            "name": "Disabled Account",
            "provider": "openai",
            "api_key": "secret-a",
            "base_url": "",
            "enabled": False,
        },
        {
            "id": "acct-enabled",
            "name": "Enabled Account",
            "provider": "openai",
            "api_key": "secret-b",
            "base_url": "",
            "enabled": True,
        },
    ]
    grant = _grant((SHARED_PROFILE, ["m-disabled", "m-enabled"]))
    monkeypatch.setattr(model_access, "admin_catalog", lambda: catalog)
    monkeypatch.setattr(model_access, "load_grant", grant)
    token = set_current_user(make_user(tmp_path))
    try:
        allowed = model_access.allowed_llm_options()
        assert [opt["model_id"] for opt in allowed["options"]] == ["m-enabled"]
        assert model_access.apply_allowed_llm_selection(
            {"profile_id": SHARED_PROFILE, "model_id": "m-enabled"}
        ) == {"profile_id": SHARED_PROFILE, "model_id": "m-enabled"}
        with pytest.raises(PermissionError):
            model_access.apply_allowed_llm_selection(
                {"profile_id": SHARED_PROFILE, "model_id": "m-disabled"}
            )
    finally:
        reset_current_user(token)


def _resolve_turn(tmp_path, monkeypatch, catalog, grant, raw=None):
    from deeptutor.services import config as config_module
    from deeptutor.services.session.turns import request_preparer

    monkeypatch.setattr(model_access, "admin_catalog", lambda: catalog)
    monkeypatch.setattr(model_access, "load_grant", grant)
    monkeypatch.setattr(
        config_module,
        "get_model_catalog_service",
        lambda: SimpleNamespace(load=lambda: catalog),
    )
    token = set_current_user(make_user(tmp_path))
    try:
        return request_preparer.resolve_turn_model_selection(raw)
    finally:
        reset_current_user(token)


def test_turn_default_pins_the_picker_active_model(tmp_path, monkeypatch):
    """A granted active model wins on the turn path too, not just in the picker."""
    catalog = _catalog(
        active=(SHARED_PROFILE, "m-second"),
        profiles=[_profile(SHARED_PROFILE, ["m-first", "m-second"])],
    )
    grant = _grant((SHARED_PROFILE, ["m-first", "m-second"]))

    allowed = _run(tmp_path, monkeypatch, catalog, grant)
    turn_selection = _resolve_turn(tmp_path, monkeypatch, catalog, grant, None)

    assert allowed["active"] == {"profile_id": SHARED_PROFILE, "model_id": "m-second"}
    assert turn_selection == allowed["active"]
    # An explicit selection still wins over the account default.
    assert _resolve_turn(
        tmp_path,
        monkeypatch,
        catalog,
        grant,
        {"profile_id": SHARED_PROFILE, "model_id": "m-first"},
    ) == {"profile_id": SHARED_PROFILE, "model_id": "m-first"}


def test_turn_default_falls_back_to_first_granted_without_active(tmp_path, monkeypatch):
    """When the active model is not granted, both paths fall back to the first option."""
    catalog = _catalog(
        active=(SHARED_PROFILE, "m-other"),
        profiles=[_profile(SHARED_PROFILE, ["m-other"]), _profile(LOCAL_PROFILE, ["m-one"])],
    )
    grant = _grant((LOCAL_PROFILE, ["m-one"]))

    allowed = _run(tmp_path, monkeypatch, catalog, grant)
    assert (
        _resolve_turn(tmp_path, monkeypatch, catalog, grant, None)
        == allowed["active"]
        == {
            "profile_id": LOCAL_PROFILE,
            "model_id": "m-one",
        }
    )


def test_turn_default_raises_no_llm_access_without_usable_models(tmp_path, monkeypatch):
    """An empty picker default never turns into a silent global-client fall-through."""
    from deeptutor.services.session.protocol import NoLlmAccess

    catalog = _catalog(
        active=(SHARED_PROFILE, "m-other"),
        profiles=[_profile(SHARED_PROFILE, ["m-other"]), _profile(LOCAL_PROFILE, ["m-gone"])],
    )
    grant = _grant((LOCAL_PROFILE, ["m-missing"]))

    assert _run(tmp_path, monkeypatch, catalog, grant)["active"] is None
    with pytest.raises(NoLlmAccess):
        _resolve_turn(tmp_path, monkeypatch, catalog, grant, None)
