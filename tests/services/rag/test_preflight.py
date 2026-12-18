from pathlib import Path

import pytest

import deeptutor.services.config as config_module
from deeptutor.services.config.runtime_settings import RuntimeSettingsService
from deeptutor.services.rag.factory import KNOWN_PROVIDERS
from deeptutor.services.rag.preflight import engine_preflight


def test_llamaindex_preflight_allows_an_inferred_embedding_dimension(monkeypatch) -> None:
    from deeptutor.services.rag import preflight

    monkeypatch.setattr(preflight, "_active_embedding", lambda: ("embedding", 0))
    report = engine_preflight("llamaindex")
    embedding = next(check for check in report["checks"] if check["key"] == "embedding")

    assert report["ok"] is True
    assert embedding["ok"] is True
    assert "inferred" in embedding["detail"]

    monkeypatch.setattr(preflight, "_active_embedding", lambda: (None, 0))
    assert engine_preflight("llamaindex")["ok"] is False


@pytest.fixture
def ima_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RuntimeSettingsService:
    """Point the account-level IMA credentials at a throwaway settings dir."""
    service = RuntimeSettingsService(tmp_path, process_env={})
    monkeypatch.setattr(config_module, "get_runtime_settings_service", lambda: service)
    return service


def test_ima_preflight_is_not_ready_without_credentials(
    ima_settings: RuntimeSettingsService,
) -> None:
    report = engine_preflight("ima")

    assert report["ok"] is False
    assert report["checks"] == [
        {
            "key": "credentials",
            "label": "IMA Client ID and API key configured",
            "ok": False,
            "detail": (
                "Add them under Credentials, or supply a pair per knowledge base "
                "when connecting one."
            ),
            "optional": False,
        }
    ]


def test_ima_preflight_reports_the_configured_client_id(
    ima_settings: RuntimeSettingsService,
) -> None:
    ima_settings.save_ima({"client_id": "cid-1", "api_key": "secret"})

    report = engine_preflight("ima")

    assert report["ok"] is True
    assert report["checks"][0]["ok"] is True
    # The Client ID is not a secret and identifies which account is wired up;
    # the API key must never reach the report.
    assert report["checks"][0]["detail"] == "cid-1"


def test_ima_preflight_needs_both_halves(ima_settings: RuntimeSettingsService) -> None:
    ima_settings.save_ima({"client_id": "cid-1", "api_key": ""})

    assert engine_preflight("ima")["ok"] is False


def test_connected_engines_report_ready_without_global_config() -> None:
    """WeKnora and Kiwix carry their settings per knowledge base."""
    for provider in ("weknora", "kiwix"):
        report = engine_preflight(provider)

        assert report["ok"] is True
        assert report["checks"] == [
            {
                "key": "connection",
                "label": "Connection details are supplied per knowledge base",
                "ok": True,
                "detail": (
                    "Enter the server URL and credentials when connecting a knowledge base."
                ),
                "optional": False,
            }
        ]


def test_every_known_provider_returns_a_preflight_report() -> None:
    """The engine page asks for every provider; a missing entry becomes a 500."""
    for provider in sorted(KNOWN_PROVIDERS):
        report = engine_preflight(provider)

        assert isinstance(report["ok"], bool)
        assert isinstance(report["checks"], list)


def test_sag2_preflight_is_ready_without_chat_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from deeptutor.services.rag import preflight

    monkeypatch.setattr(preflight, "_active_chat_model", lambda: (None, ""))
    report = engine_preflight("sag2")
    by_key = {check["key"]: check for check in report["checks"]}

    assert report["ok"] is True
    assert by_key["fts5"]["ok"] is True
    assert by_key["chat"]["ok"] is False
    assert by_key["chat"]["optional"] is True


def test_sag2_preflight_reports_active_chat_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from deeptutor.services.rag import preflight

    monkeypatch.setattr(preflight, "_active_chat_model", lambda: ("gpt-4o-mini", "openai"))
    report = engine_preflight("sag2")
    by_key = {check["key"]: check for check in report["checks"]}

    assert report["ok"] is True
    assert by_key["chat"]["ok"] is True
    assert "gpt-4o-mini" in by_key["chat"]["detail"]


def test_sag2_preflight_fails_when_fts5_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    def _broken_connect(*_args, **_kwargs):
        raise sqlite3.OperationalError("no such module: fts5")

    monkeypatch.setattr(sqlite3, "connect", _broken_connect)
    report = engine_preflight("sag2")
    by_key = {check["key"]: check for check in report["checks"]}

    assert report["ok"] is False
    assert by_key["fts5"]["ok"] is False
    assert "fts5" in by_key["fts5"]["detail"]
