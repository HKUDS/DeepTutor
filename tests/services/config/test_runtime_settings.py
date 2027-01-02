from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest

from deeptutor.services.config import runtime_settings
from deeptutor.services.config.model_catalog import SERVICE_NAMES
from deeptutor.services.config.runtime_settings import (
    SETTINGS_DERIVED_ENV_KEYS,
    RuntimeSettingsService,
    ensure_runtime_settings_files,
)

RUNTIME_ENV_KEYS = (
    "DEEPTUTOR_VERSION_CHECK_ENABLED",
    "BACKEND_PORT",
    "FRONTEND_PORT",
    "NEXT_PUBLIC_API_BASE_EXTERNAL",
    "PUBLIC_API_BASE",
    "NEXT_PUBLIC_API_BASE",
    "CORS_ORIGIN",
    "CORS_ORIGINS",
    "DISABLE_SSL_VERIFY",
    "CHAT_ATTACHMENT_DIR",
    "AUTH_ENABLED",
    "NEXT_PUBLIC_AUTH_ENABLED",
    "AUTH_USERNAME",
    "AUTH_PASSWORD_HASH",
    "AUTH_TOKEN_EXPIRE_HOURS",
    "AUTH_COOKIE_SECURE",
    "POCKETBASE_URL",
    "POCKETBASE_PORT",
    "POCKETBASE_EXTERNAL_URL",
    "POCKETBASE_ADMIN_EMAIL",
    "POCKETBASE_ADMIN_PASSWORD",
)


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _clear_runtime_env(monkeypatch) -> None:
    for key in RUNTIME_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_runtime_settings_creates_defaults_without_reading_dotenv(tmp_path: Path) -> None:
    legacy_env = tmp_path / ".env"
    legacy_env.write_text(
        "BACKEND_PORT=9001\nAUTH_ENABLED=true\nPOCKETBASE_URL=http://legacy.invalid\n",
        encoding="utf-8",
    )
    service = RuntimeSettingsService(tmp_path / "settings")

    assert service.load_system(include_process_overrides=False)["backend_port"] == 8001
    assert service.load_system(include_process_overrides=False)["version_check_enabled"] is True
    assert service.load_auth(include_process_overrides=False)["enabled"] is False
    assert service.load_integrations(include_process_overrides=False)["pocketbase_url"] == ""

    assert _read_json(service.path_for("system"))["backend_port"] == 8001
    assert _read_json(service.path_for("auth"))["enabled"] is False


def test_capability_routing_defaults_to_disabled(tmp_path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    assert service.load_system()["capability_routing_enabled"] is False


def test_web_search_source_filter_defaults_to_safe_runtime_json(tmp_path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings")

    assert service.load_system()["web_search_source_filtering"] == {
        "enabled": True,
        "blocked_domains": [],
        "trusted_domains": [],
        "content_filtering": True,
        "use_educational_trusted_domains": False,
        "use_moderation": False,
    }

    service.save_system(
        {
            "web_search_source_filtering": {
                "enabled": True,
                "blocked_domains": ["unsafe.example"],
                "trusted_domains": [],
                "content_filtering": False,
                "use_educational_trusted_domains": True,
                "use_moderation": True,
            }
        }
    )
    assert service.load_system()["web_search_source_filtering"] == {
        "enabled": True,
        "blocked_domains": ["unsafe.example"],
        "trusted_domains": [],
        "content_filtering": False,
        "use_educational_trusted_domains": True,
        "use_moderation": True,
    }


def test_runtime_process_env_is_explicit_override(tmp_path: Path) -> None:
    service = RuntimeSettingsService(
        tmp_path / "settings",
        process_env={
            "DEEPTUTOR_VERSION_CHECK_ENABLED": "false",
            "BACKEND_PORT": "9100",
            "AUTH_ENABLED": "true",
            "POCKETBASE_PORT": "9090",
        },
    )
    service.save_system({"backend_port": 8001, "frontend_port": 3782})
    service.save_auth({"enabled": False, "username": "admin"})
    service.save_integrations({"pocketbase_port": 8090})

    assert service.load_system()["backend_port"] == 9100
    assert service.load_system()["version_check_enabled"] is False
    assert service.load_auth()["enabled"] is True
    assert service.load_integrations()["pocketbase_port"] == 9090
    assert _read_json(service.path_for("system"))["backend_port"] == 8001
    assert _read_json(service.path_for("auth"))["enabled"] is False
    assert _read_json(service.path_for("integrations"))["pocketbase_port"] == 8090


def test_render_environment_uses_json_backed_runtime_names(monkeypatch, tmp_path: Path) -> None:
    _clear_runtime_env(monkeypatch)
    service = RuntimeSettingsService(tmp_path / "settings")
    service.save_system(
        {
            "backend_port": 8010,
            "frontend_port": 3790,
            "cors_origins": ["https://app.example"],
            "disable_ssl_verify": True,
        }
    )
    service.save_auth({"enabled": True, "username": "admin", "token_expire_hours": 12})
    service.save_integrations(
        {
            "pocketbase_url": "http://pocketbase:8090",
            "pocketbase_admin_email": "admin@example.com",
        }
    )

    env = service.render_environment()

    assert env["BACKEND_PORT"] == "8010"
    assert env["DEEPTUTOR_VERSION_CHECK_ENABLED"] == "true"
    assert env["FRONTEND_PORT"] == "3790"
    assert env["CORS_ORIGINS"] == "https://app.example"
    assert env["DISABLE_SSL_VERIFY"] == "true"
    assert env["AUTH_ENABLED"] == "true"
    assert env["NEXT_PUBLIC_AUTH_ENABLED"] == "true"
    # Server-side proxy contract consumed by web/proxy.ts (the Next.js
    # middleware). DEEPTUTOR_AUTH_ENABLED gates the login redirect;
    # DEEPTUTOR_API_BASE_URL is where the frontend server reaches the backend
    # (falls back to the IPv4 loopback on <backend_port> when no in-network /
    # external base is configured — see the dedicated test below for why).
    assert env["DEEPTUTOR_AUTH_ENABLED"] == "true"
    assert env["DEEPTUTOR_API_BASE_URL"] == "http://127.0.0.1:8010"
    assert env["AUTH_TOKEN_EXPIRE_HOURS"] == "12"
    assert env["POCKETBASE_URL"] == "http://pocketbase:8090"
    assert "AUTH_SECRET" not in env


def test_api_base_url_falls_back_to_ipv4_loopback(monkeypatch, tmp_path: Path) -> None:
    """The server-side backend address must never be spelled "localhost".

    On a dual-stack host that name resolves to ::1 first, while uvicorn binds
    0.0.0.0 (IPv4 only) — so every /api/* rewrite issued by web/proxy.ts fails
    to connect. The launcher was fixed in #784; this is the Docker entrypoint
    path, which renders the same variable and must agree with it.
    """
    _clear_runtime_env(monkeypatch)
    service = RuntimeSettingsService(tmp_path / "settings")
    service.save_system({"backend_port": 8042})

    env = service.render_environment()

    assert env["DEEPTUTOR_API_BASE_URL"] == "http://127.0.0.1:8042"


def test_api_base_url_prefers_a_configured_base_over_the_loopback(
    monkeypatch, tmp_path: Path
) -> None:
    """The loopback is only a fallback: an explicit base still wins."""
    _clear_runtime_env(monkeypatch)
    service = RuntimeSettingsService(tmp_path / "settings")
    service.save_system(
        {
            "backend_port": 8042,
            "next_public_api_base": "http://backend.internal:9000",
        }
    )

    env = service.render_environment()

    assert env["DEEPTUTOR_API_BASE_URL"] == "http://backend.internal:9000"


def test_system_settings_accept_public_api_base_alias_and_normalize_origins(
    monkeypatch, tmp_path: Path
) -> None:
    _clear_runtime_env(monkeypatch)
    service = RuntimeSettingsService(tmp_path / "settings")

    system = service.save_system(
        {
            "public_api_base": "https://api.example.com/base",
            "cors_origins": "app.example.com; https://learn.example.com/path",
        }
    )

    assert system["next_public_api_base_external"] == "https://api.example.com/base"
    assert system["cors_origins"] == [
        "http://app.example.com",
        "https://learn.example.com",
    ]
    assert "public_api_base" not in _read_json(service.path_for("system"))


def test_exported_environment_does_not_become_runtime_override(monkeypatch, tmp_path: Path) -> None:
    _clear_runtime_env(monkeypatch)

    service = RuntimeSettingsService(tmp_path / "settings")
    service.save_system({"backend_port": 8010})
    service.save_auth({"enabled": False})

    service.export_environment(overwrite=True)
    assert service.load_system()["backend_port"] == 8010
    assert service.load_auth()["enabled"] is False

    service.save_system({"backend_port": 8020})
    service.save_auth({"enabled": True})

    assert service.load_system()["backend_port"] == 8020
    assert service.load_auth()["enabled"] is True


def test_existing_process_environment_remains_deployment_override(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BACKEND_PORT", "9100")
    service = RuntimeSettingsService(tmp_path / "settings")
    service.save_system({"backend_port": 8010})

    service.export_environment(overwrite=True)
    service.save_system({"backend_port": 8020})

    assert service.load_system()["backend_port"] == 9100


def test_startup_ensure_creates_missing_runtime_jsons_with_defaults(
    monkeypatch, tmp_path: Path
) -> None:
    _clear_runtime_env(monkeypatch)
    settings_dir = tmp_path / "settings"

    from deeptutor.services.config import model_catalog as model_catalog_module
    from deeptutor.services.config import runtime_settings as runtime_settings_module

    runtime_settings_module.RuntimeSettingsService._instances.clear()
    model_catalog_module.ModelCatalogService._instances.clear()
    monkeypatch.setattr(runtime_settings_module, "_global_settings_dir", lambda: settings_dir)
    monkeypatch.setattr(
        model_catalog_module.get_path_service(),
        "get_settings_file",
        lambda name: settings_dir / f"{name}.json",
    )

    ensure_runtime_settings_files()

    assert (settings_dir / "system.json").exists()
    assert (settings_dir / "auth.json").exists()
    assert (settings_dir / "integrations.json").exists()
    assert (settings_dir / "document_parsing.json").exists()
    assert (settings_dir / "model_catalog.json").exists()
    _parsing_file = _read_json(settings_dir / "document_parsing.json")
    assert _parsing_file["version"] == 2
    assert _parsing_file["engines"]["mineru"]["mode"] == "local"
    assert _read_json(settings_dir / "system.json")["backend_port"] == 8001
    assert _read_json(settings_dir / "auth.json")["enabled"] is False
    assert _read_json(settings_dir / "integrations.json")["pocketbase_url"] == ""
    assert set(_read_json(settings_dir / "model_catalog.json")["services"]) == set(SERVICE_NAMES)


def test_unparseable_system_json_is_not_replaced_with_defaults(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    system_path = service.path_for("system")
    system_path.parent.mkdir(parents=True, exist_ok=True)

    # A hand-edited document with a trailing comma: the settings are there, but
    # the file does not decode, so it must be kept rather than reset.
    broken = b'{"backend_port": 9000, "cors_origins": ["https://tutor.example.com"],}'
    system_path.write_bytes(broken)

    with caplog.at_level(logging.WARNING, logger="deeptutor.services.config.runtime_settings"):
        assert service.load_system()["backend_port"] == 8001
        assert service.load_system()["backend_port"] == 8001

    assert system_path.read_bytes() == broken
    # One report per warning window, not one per load_system() call.
    unreadable = [
        record for record in caplog.records if "unreadable" in record.getMessage().lower()
    ]
    assert len(unreadable) == 1
    assert str(system_path) in unreadable[0].getMessage()
    assert "JSONDecodeError" in unreadable[0].getMessage()

    # The suppression is time-based, not permanent: past the window the same
    # document is reported again, so a log configured after the startup load
    # still receives the warning.
    caplog.clear()
    with monkeypatch.context() as patch:
        patch.setattr(runtime_settings, "_UNREADABLE_DOCUMENT_WARNING_INTERVAL_SECONDS", 0.0)
        with caplog.at_level(logging.WARNING, logger="deeptutor.services.config.runtime_settings"):
            assert service.load_system()["backend_port"] == 8001
    assert len([r for r in caplog.records if "unreadable" in r.getMessage().lower()]) == 1

    # A document that decodes but is not a JSON object is kept too.
    not_an_object = b"[1, 2, 3]"
    system_path.write_bytes(not_an_object)
    assert service.load_system()["backend_port"] == 8001
    assert system_path.read_bytes() == not_an_object

    # An absent document is still created from the defaults.
    system_path.unlink()
    assert service.load_system()["backend_port"] == 8001
    assert _read_json(system_path)["backend_port"] == 8001


def test_mineru_defaults_and_normalization(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})

    defaults = service.load_mineru(include_process_overrides=False)
    assert defaults["mode"] == "local"
    assert defaults["model_version"] == "hybrid-engine"
    assert defaults["api_token"] == ""

    saved = service.save_mineru(
        {
            "mode": "CLOUD",  # case-insensitive
            "api_base_url": "https://mineru.net/",  # trailing slash stripped
            "api_token": "  tok-123  ",  # trimmed
            "model_version": "bogus",  # invalid → pipeline
            "language": "",  # empty → auto
            "enable_formula": "no",  # coerced to bool
            "is_ocr": 1,
        }
    )
    assert saved["mode"] == "cloud"
    assert saved["api_base_url"] == "https://mineru.net"
    assert saved["api_token"] == "tok-123"
    assert saved["model_version"] == "pipeline"
    assert saved["language"] == "auto"
    assert saved["enable_formula"] is False
    assert saved["is_ocr"] is True
    assert (
        service.save_mineru({"mode": "local", "model_version": "vlm"})["model_version"]
        == "vlm-engine"
    )
    assert (
        service.save_mineru({"mode": "local", "model_version": "hybrid"})["model_version"]
        == "hybrid-engine"
    )
    # Unknown mode falls back to local.
    assert service.save_mineru({"mode": "weird"})["mode"] == "local"

    pooled = service.save_mineru({"mode": "cloud", "api_token": [" tok-a ", "tok-b"]})
    assert pooled["api_token"] == ["tok-a", "tok-b"]

    # Model-download fields: source whitelisted, endpoint trimmed.
    saved = service.save_mineru(
        {
            "model_download_source": "ModelScope",
            "model_download_endpoint": " https://hf-mirror.com/ ",
        }
    )
    assert saved["model_download_source"] == "modelscope"
    assert saved["model_download_endpoint"] == "https://hf-mirror.com"
    assert service.save_mineru({"model_download_source": "weird"})["model_download_source"] == (
        "huggingface"
    )


def test_mineru_local_cli_path_roundtrip(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    saved = service.save_mineru({"local_cli_path": "  /envs/mineru/bin/mineru  "})
    assert saved["local_cli_path"] == "/envs/mineru/bin/mineru"
    assert service.load_mineru()["local_cli_path"] == "/envs/mineru/bin/mineru"
    # Default is empty (auto-detect from PATH).
    assert service.save_mineru({})["local_cli_path"] == ""


def test_docling_defaults_and_normalization(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})

    full = service.load_document_parsing(include_process_overrides=False)
    defaults = full["engines"]["docling"]
    assert defaults["mode"] == "local"
    assert defaults["api_base_url"] == "http://localhost:5001"
    assert defaults["api_token"] == ""
    assert defaults["do_ocr"] is False
    assert defaults["do_table_structure"] is True
    assert defaults["allow_local_model_download"] is False

    saved = service.save_document_parsing(
        {
            "engines": {
                "docling": {
                    "mode": "REMOTE",  # case-insensitive
                    "api_base_url": "http://192.168.2.162:5001/",  # trailing slash stripped
                    "api_token": "  key-123  ",  # trimmed
                    "do_ocr": "yes",  # coerced to bool
                }
            }
        }
    )["engines"]["docling"]
    assert saved["mode"] == "remote"
    assert saved["api_base_url"] == "http://192.168.2.162:5001"
    assert saved["api_token"] == "key-123"
    assert saved["do_ocr"] is True
    # Unknown mode falls back to local; invalid URL falls back to the default.
    assert (
        service.save_document_parsing({"engines": {"docling": {"mode": "weird"}}})["engines"][
            "docling"
        ]["mode"]
        == "local"
    )
    assert (
        service.save_document_parsing({"engines": {"docling": {"api_base_url": ""}}})["engines"][
            "docling"
        ]["api_base_url"]
        == "http://localhost:5001"
    )


def test_docling_process_env_override(tmp_path: Path) -> None:
    service = RuntimeSettingsService(
        tmp_path / "settings",
        process_env={
            "DOCLING_MODE": "remote",
            "DOCLING_API_BASE_URL": "http://docling:5001",
            "DOCLING_API_TOKEN": "env-key",
        },
    )
    service.save_document_parsing(
        {"engines": {"docling": {"mode": "local", "api_token": "file-key"}}}
    )

    full = service.load_document_parsing()
    docling = full["engines"]["docling"]
    assert docling["mode"] == "remote"
    assert docling["api_base_url"] == "http://docling:5001"
    assert docling["api_token"] == "env-key"
    # Persisted file keeps on-disk values, not the env overrides.
    persisted = _read_json(service.path_for("document_parsing"))["engines"]["docling"]
    assert persisted["mode"] == "local"
    assert persisted["api_token"] == "file-key"

    # Without env, the file value is returned.
    plain = RuntimeSettingsService(tmp_path / "settings", process_env={})
    assert plain.load_document_parsing()["engines"]["docling"]["api_token"] == "file-key"


def test_tika_defaults_and_normalization(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})

    defaults = service.load_document_parsing(include_process_overrides=False)["engines"]["tika"]
    assert defaults["server_url"] == "http://localhost:9998"

    saved = service.save_document_parsing(
        {"engines": {"tika": {"server_url": "http://192.168.2.162:9998/"}}}
    )["engines"]["tika"]
    assert saved["server_url"] == "http://192.168.2.162:9998"
    assert (
        service.save_document_parsing({"engines": {"tika": {"server_url": ""}}})["engines"]["tika"][
            "server_url"
        ]
        == "http://localhost:9998"
    )


def test_tika_process_env_override(tmp_path: Path) -> None:
    service = RuntimeSettingsService(
        tmp_path / "settings",
        process_env={"TIKA_SERVER_URL": "http://tika:9998"},
    )
    service.save_document_parsing({"engines": {"tika": {"server_url": "http://localhost:9998"}}})

    assert service.load_document_parsing()["engines"]["tika"]["server_url"] == "http://tika:9998"
    persisted = _read_json(service.path_for("document_parsing"))["engines"]["tika"]
    assert persisted["server_url"] == "http://localhost:9998"

    plain = RuntimeSettingsService(tmp_path / "settings", process_env={})
    assert plain.load_document_parsing()["engines"]["tika"]["server_url"] == "http://localhost:9998"


def test_mineru_process_env_override(tmp_path: Path) -> None:
    service = RuntimeSettingsService(
        tmp_path / "settings",
        process_env={
            "MINERU_MODE": "cloud",
            "MINERU_API_TOKEN": "env-token",
            "MINERU_LOCAL_CLI_PATH": "/env/bin/mineru",
        },
    )
    service.save_mineru({"mode": "local", "api_token": "file-token"})

    effective = service.load_mineru()
    assert effective["mode"] == "cloud"
    assert effective["api_token"] == "env-token"
    assert effective["local_cli_path"] == "/env/bin/mineru"
    # The persisted file keeps the on-disk values (nested under engines.mineru),
    # not the env overrides.
    persisted = _read_json(service.path_for("document_parsing"))["engines"]["mineru"]
    assert persisted["mode"] == "local"
    assert persisted["api_token"] == "file-token"


def test_document_parsing_v1_to_v2_migration(tmp_path: Path) -> None:
    """A legacy flat mineru.json is folded into engines.mineru on first load,
    with the active engine pinned to MinerU (preserve existing behavior)."""
    from deeptutor.services.config.runtime_settings import _atomic_write_json

    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    legacy = {
        "version": 1,
        "mode": "cloud",
        "api_token": "legacy-tok",
        "model_version": "vlm",
        "language": "ch",
    }
    _atomic_write_json(service.path_for("mineru"), legacy)

    full = service.load_document_parsing(include_process_overrides=False)
    assert full["version"] == 2
    assert full["engine"] == "mineru"  # migrated installs keep MinerU
    mineru = full["engines"]["mineru"]
    assert mineru["mode"] == "cloud"
    assert mineru["api_token"] == "legacy-tok"
    assert mineru["model_version"] == "vlm"
    assert mineru["language"] == "ch"
    assert mineru["allow_local_model_download"] is False
    # All engines are always present after normalization.
    assert set(full["engines"]) == {
        "paddle",
        "text_only",
        "mineru",
        "docling",
        "markitdown",
        "pymupdf4llm",
        "liteparse",
        "tika",
    }
    # Migration is persisted to the renamed file (v2, no top-level flat keys);
    # the legacy mineru.json is gone.
    assert not service.path_for("mineru").exists()
    on_disk = _read_json(service.path_for("document_parsing"))
    assert on_disk["version"] == 2
    assert "mode" not in on_disk


def test_document_parsing_legacy_filename_rename(tmp_path: Path) -> None:
    """A pre-existing v2 ``mineru.json`` is renamed to ``document_parsing.json``
    on first load, preserving its contents."""
    from deeptutor.services.config.runtime_settings import _atomic_write_json

    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    existing = service.save_document_parsing({"engine": "docling"})
    # save_document_parsing already writes the new filename; simulate an old
    # install by moving it back to the legacy name.
    service.path_for("document_parsing").rename(service.path_for("mineru"))
    assert service.path_for("mineru").exists()
    assert not service.path_for("document_parsing").exists()

    full = service.load_document_parsing(include_process_overrides=False)
    assert full["engine"] == "docling"
    assert full["engines"]["mineru"] == existing["engines"]["mineru"]
    # File was renamed in place, not duplicated.
    assert service.path_for("document_parsing").exists()
    assert not service.path_for("mineru").exists()


def test_document_parsing_fresh_default_engine_is_text_only(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    full = service.load_document_parsing(include_process_overrides=False)
    assert full["engine"] == "text_only"
    assert full["engines"]["text_only"] == {}


def test_mineru_allow_local_model_download_default_off_and_env(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    assert service.load_mineru()["allow_local_model_download"] is False
    assert (
        service.save_mineru({"allow_local_model_download": True})["allow_local_model_download"]
        is True
    )

    env_service = RuntimeSettingsService(
        tmp_path / "settings2",
        process_env={"MINERU_ALLOW_LOCAL_MODEL_DOWNLOAD": "1"},
    )
    assert env_service.load_mineru()["allow_local_model_download"] is True


def test_runtime_settings_can_ignore_process_overrides(tmp_path: Path) -> None:
    service = RuntimeSettingsService(
        tmp_path / "settings",
        process_env={
            "DEEPTUTOR_IGNORE_PROCESS_ENV_OVERRIDES": "1",
            "BACKEND_PORT": "9901",
            "AUTH_ENABLED": "true",
        },
    )
    service.save_system({"backend_port": 8001})
    service.save_auth({"enabled": False})

    assert service.load_system()["backend_port"] == 8001
    assert service.load_auth()["enabled"] is False


def test_update_check_toggle_takes_effect_while_the_launcher_managed_backend_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Saving the toggle must change what the live backend reports (#1536).

    ``deeptutor start`` renders system.json into the backend child's
    environment, so ``DEEPTUTOR_VERSION_CHECK_ENABLED`` used to reach it
    indistinguishable from an operator-set deployment override — and an
    override outranks the file forever. Turning "check for updates" off wrote
    the file while the live API kept answering with the startup value
    (``AFTER_FALSE LIVE=True FILE=False``).
    """
    # ``deeptutor start`` exports with ``overwrite=True`` into its own process
    # environment; the dict keeps this test's export out of the real one.
    monkeypatch.setattr(os, "environ", {})
    launcher = RuntimeSettingsService(tmp_path / "settings", process_env={})
    launcher.save_system({"version_check_enabled": True, "backend_port": 8001})
    rendered = launcher.export_environment(overwrite=True)

    # What the launcher hands its children: the rendered settings, plus the port
    # it resolved after a conflict, plus the list of keys that really did come
    # out of the files.
    child_env = {**rendered, "BACKEND_PORT": "8100"}
    child_env[SETTINGS_DERIVED_ENV_KEYS] = ",".join(
        sorted(
            key
            for key in launcher.settings_derived_keys()
            if child_env.get(key) == rendered.get(key)
        )
    )
    backend = RuntimeSettingsService(tmp_path / "settings", process_env=child_env)

    assert backend.load_system()["version_check_enabled"] is True
    backend.save_system({**backend.load_system(), "version_check_enabled": False})
    assert backend.load_system()["version_check_enabled"] is False
    assert _read_json(backend.path_for("system"))["version_check_enabled"] is False
    backend.save_system({**backend.load_system(), "version_check_enabled": True})
    assert backend.load_system()["version_check_enabled"] is True

    # The port the launcher resolved is not a settings-derived value, so the
    # environment still outranks the file for it.
    assert backend.load_system()["backend_port"] == 8100


def test_operator_env_still_outranks_the_file_in_a_launcher_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A variable the operator set is passed through, not relabelled (#1536)."""
    operator_env = {"DEEPTUTOR_VERSION_CHECK_ENABLED": "false"}
    monkeypatch.setattr(os, "environ", dict(operator_env))
    launcher = RuntimeSettingsService(tmp_path / "settings", process_env=operator_env)
    launcher.save_system({"version_check_enabled": True})

    launcher.export_environment(overwrite=True)
    assert "DEEPTUTOR_VERSION_CHECK_ENABLED" not in launcher.settings_derived_keys()

    backend = RuntimeSettingsService(
        tmp_path / "settings",
        process_env={
            **operator_env,
            SETTINGS_DERIVED_ENV_KEYS: ",".join(sorted(launcher.settings_derived_keys())),
        },
    )
    assert backend.load_system()["version_check_enabled"] is False


def test_auth_private_login_hosts_process_env_override(tmp_path: Path) -> None:
    service = RuntimeSettingsService(
        tmp_path / "settings",
        process_env={"AUTH_PRIVATE_LOGIN_HOSTS": "Private.Example;tailnet.example:8443"},
    )
    service.save_auth({"private_login_hosts": ["unused.example"]})

    assert service.load_auth()["private_login_hosts"] == [
        "private.example",
        "tailnet.example:8443",
    ]
    assert _read_json(service.path_for("auth"))["private_login_hosts"] == ["unused.example"]


def test_chat_attachment_limits_defaults_and_clamping(tmp_path: Path) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    system = service.load_system()
    assert system["chat_attachment_max_file_mb"] == 20
    assert system["chat_attachment_max_total_mb"] == 25
    assert system["chat_attachment_max_chars_per_doc"] == 200_000
    assert system["chat_attachment_max_chars_total"] == 150_000

    # Total below the per-file cap is contradictory — lifted to match.
    saved = service.save_system(
        {"chat_attachment_max_file_mb": 200, "chat_attachment_max_total_mb": 50}
    )
    assert saved["chat_attachment_max_file_mb"] == 200
    assert saved["chat_attachment_max_total_mb"] == 200

    # Out-of-range / garbage values clamp or fall back to defaults.
    saved = service.save_system(
        {
            "chat_attachment_max_file_mb": 10_000,
            "chat_attachment_max_total_mb": 0,
            "chat_attachment_max_chars_per_doc": "not-a-number",
            "chat_attachment_max_chars_total": 1,
        }
    )
    assert saved["chat_attachment_max_file_mb"] == 1024
    assert saved["chat_attachment_max_total_mb"] == 1024
    assert saved["chat_attachment_max_chars_per_doc"] == 200_000
    assert saved["chat_attachment_max_chars_total"] == 10_000


def test_chat_attachment_limits_env_overrides(tmp_path: Path) -> None:
    service = RuntimeSettingsService(
        tmp_path / "settings",
        process_env={
            "CHAT_ATTACHMENT_MAX_FILE_MB": "64",
            "CHAT_ATTACHMENT_MAX_TOTAL_MB": "128",
            "CHAT_ATTACHMENT_MAX_CHARS_PER_DOC": "400000",
            "CHAT_ATTACHMENT_MAX_CHARS_TOTAL": "300000",
        },
    )
    service.save_system({})

    effective = service.load_system()
    assert effective["chat_attachment_max_file_mb"] == 64
    assert effective["chat_attachment_max_total_mb"] == 128
    assert effective["chat_attachment_max_chars_per_doc"] == 400_000
    assert effective["chat_attachment_max_chars_total"] == 300_000
    # The file keeps the stored (default) values — env is a process override.
    assert _read_json(service.path_for("system"))["chat_attachment_max_file_mb"] == 20


def test_compute_ws_max_size_floor_and_inflation() -> None:
    from deeptutor.services.config.runtime_settings import compute_ws_max_size

    # Small totals never drop below uvicorn's 16MB default.
    assert compute_ws_max_size(1 * 1024 * 1024) == 16 * 1024 * 1024
    # Large totals get base64 inflation (×4/3) plus envelope slack.
    total = 100 * 1024 * 1024
    derived = compute_ws_max_size(total)
    assert derived > (total * 4) // 3
    assert derived == (total * 4) // 3 + 8 * 1024 * 1024


def test_pipeline_patch_preserves_credentials_and_ignores_process_override(tmp_path):
    service = RuntimeSettingsService(tmp_path, process_env={"IMA_API_KEY": "from-env"})
    service.save_ima({"client_id": "first", "api_key": "stored"})
    service.update_rag_pipeline("ima", {"client_id": "second"})
    assert service.load_ima()["api_key"] == "from-env"
    saved = service.load_ima(include_process_overrides=False)
    assert saved["client_id"] == "second"
    assert saved["api_key"] == "stored"


def test_concurrent_pipeline_patches_preserve_both_fields(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    first = RuntimeSettingsService(tmp_path, process_env={})
    second = RuntimeSettingsService(tmp_path, process_env={})
    validating, started, release, finished = Event(), Event(), Event(), Event()

    def pause(current, candidate):
        validating.set()
        assert release.wait(5)

    def update_second():
        started.set()
        second.update_rag_pipeline("llamaindex", {"chunk_size": 777})
        finished.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(first.update_rag_pipeline, "llamaindex", {"top_k": 31}, validate=pause)
        try:
            assert validating.wait(5)
            two = pool.submit(update_second)
            assert started.wait(5)
            assert not finished.wait(0.1)
        finally:
            release.set()
        one.result()
        two.result()
    saved = first.load_llamaindex()
    assert saved["top_k"] == 31
    assert saved["chunk_size"] == 777
