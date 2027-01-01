"""Codex OAuth orchestration and managed model-catalog integration."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager, suppress
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import logging
from pathlib import Path
import secrets
import shutil
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from deeptutor.services.config.model_catalog import ModelCatalogService
from deeptutor.services.config.runtime_settings import load_system_settings

from .catalog import CodexModelCatalog
from .constants import (
    CODEX_AUTO_REFRESH_FAILURE_BACKOFF_SECONDS,
    CODEX_AUTO_REFRESH_INTERVAL_SECONDS,
    CODEX_AUTO_REFRESH_LEASE_SECONDS,
    CODEX_CALLBACK_PATH,
    CODEX_CALLBACK_PORTS,
    CODEX_LOGIN_TIMEOUT_SECONDS,
)
from .contracts import (
    CatalogSnapshot,
    CodexAuthError,
    CodexCredentials,
    CodexModel,
    CodexToken,
    TokenClaims,
    decode_codex_jwt,
    normalize_codex_reasoning_levels,
)
from .oauth import (
    CodexOAuthClient,
    LoopbackCallback,
    OAuthCallbackResult,
    PkceCodes,
    build_authorize_url,
    generate_pkce,
    oauth_state_matches,
)
from .storage import CodexCredentialStore

logger = logging.getLogger(__name__)

MANAGED_BY = "openai_codex_oauth"
CODEX_PROFILE_ID = "llm-profile-openai-codex-managed"


@dataclass(frozen=True)
class CatalogSyncResult:
    catalog: dict[str, Any]
    activated: bool


@dataclass
class _LoginOperation:
    operation_id: str
    state_secret: str
    pkce: PkceCodes
    callback: Any
    redirect_uri: str
    authorize_url: str
    deadline: float
    expected_generation: int
    operation_state: str = "waiting"
    error_code: str | None = None
    activated: bool = False
    task: asyncio.Task[None] | None = None


def parse_oauth_callback_url(
    raw: str, expected_redirect_uri: str
) -> tuple[str | None, str | None, str | None]:
    """Read ``code`` / ``state`` / ``error`` out of a pasted callback address.

    The browser lands on the loopback listener's address. Under Docker that
    listener is inside the container and the standard compose file publishes
    only the Web and API ports, so the user can read the address off their
    address bar while the process never receives it (#1252). Pasting it back
    is the recovery path — which makes this string untrusted input that is
    parsed and then dropped. Nothing here fetches the address, stores it, or
    puts it in a reply.

    It must be *this* login's callback address: same scheme, host, port and
    path as the redirect URI this process registered with the provider, so a
    pasted address cannot redirect the exchange anywhere else. A parameter
    given twice is ambiguous rather than merely untidy, and is refused instead
    of silently resolved to one of the two.
    """

    def _fail(message: str) -> CodexAuthError:
        return CodexAuthError("callback_url_invalid", message, 400)

    try:
        pasted = urlsplit(raw.strip())
        expected = urlsplit(expected_redirect_uri)
    except ValueError as exc:
        raise _fail("That does not look like a callback address.") from exc
    if not pasted.scheme or not pasted.netloc:
        raise _fail("Paste the whole address, including http://.")
    same_target = (
        pasted.scheme.lower() == expected.scheme.lower()
        and (pasted.hostname or "").lower() == (expected.hostname or "").lower()
        and pasted.port == expected.port
        and pasted.path.rstrip("/") == expected.path.rstrip("/")
    )
    if not same_target:
        raise _fail("That address is not the callback this sign-in is waiting for.")

    params = parse_qs(pasted.query, keep_blank_values=True)
    if any(len(values) > 1 for values in params.values()):
        raise _fail("That address repeats an OAuth parameter.")
    code = (params.get("code") or [None])[0]
    state = (params.get("state") or [None])[0]
    error = (params.get("error") or [None])[0]
    if not code and not error:
        raise _fail("That address carries no authorization result.")
    return code, state, error


def ssh_forward_command(callback_port: int, forward_port: int) -> str:
    return f"ssh -N -L {callback_port}:127.0.0.1:{forward_port} <ssh-user>@<server-host>"


def codex_model_id(slug: str) -> str:
    digest = hashlib.sha256(slug.encode("utf-8")).hexdigest()[:16]
    return f"llm-model-openai-codex-{digest}"


def _stale_codex_config() -> CodexAuthError:
    """The one 409 every runtime-profile rejection raises."""
    return CodexAuthError(
        "codex_catalog_unavailable",
        "Refresh Codex models before using this configuration.",
        409,
    )


def _codex_account_binding(account_id: str) -> str:
    return hashlib.sha256(account_id.encode("utf-8")).hexdigest()


def _managed_model(
    model: CodexModel,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    managed = {
        "id": codex_model_id(model.slug),
        "name": model.display_name,
        "model": model.slug,
        "managed_by": MANAGED_BY,
        "codex_priority": model.priority,
        "codex_default_reasoning_level": model.default_reasoning_level,
        "codex_supported_reasoning_levels": list(model.supported_reasoning_levels),
        "codex_supports_reasoning_summary": model.supports_reasoning_summary,
        "codex_supports_parallel_tool_calls": model.supports_parallel_tool_calls,
        "codex_use_responses_lite": model.use_responses_lite,
    }
    context_window = model.context_window or model.max_context_window
    if context_window is not None:
        managed["context_window"] = str(context_window)
        managed["context_window_source"] = "metadata"
    if reasoning_effort in model.supported_reasoning_levels:
        managed["reasoning_effort"] = reasoning_effort
    return managed


def _managed_profile(
    snapshot: CatalogSnapshot,
    reasoning_efforts: Mapping[str, str] | None = None,
    *,
    account_binding: str | None = None,
) -> dict[str, Any]:
    overrides = reasoning_efforts or {}
    profile = {
        "id": CODEX_PROFILE_ID,
        "name": "OpenAI Codex",
        "binding": "openai_codex",
        "base_url": "https://chatgpt.com/backend-api",
        "api_key": "",
        "api_version": "",
        "extra_headers": {},
        "managed_by": MANAGED_BY,
        "read_only": True,
        # A Codex token authorizes exactly one person's ChatGPT plan, so this
        # profile stays with the operator who signed in and is never shared with
        # other users through grants (see deeptutor/multi_user/model_access.py).
        "owner_bound": True,
        "models": [_managed_model(model, overrides.get(model.slug)) for model in snapshot.models],
    }
    if account_binding is not None:
        profile["codex_account_binding"] = account_binding
    return profile


def _managed_profile_indexes(profiles: list[Any]) -> list[int]:
    return [
        index
        for index, profile in enumerate(profiles)
        if isinstance(profile, Mapping) and profile.get("managed_by") == MANAGED_BY
    ]


def _reasoning_efforts(profile: Mapping[str, Any]) -> dict[str, str]:
    models = profile.get("models")
    if not isinstance(models, list):
        return {}
    overrides: dict[str, str] = {}
    for model in models:
        if not isinstance(model, Mapping):
            continue
        slug = model.get("model")
        effort = model.get("reasoning_effort")
        if isinstance(slug, str) and slug and isinstance(effort, str) and effort:
            overrides.setdefault(slug, effort)
    return overrides


def _managed_reasoning_levels(model: Mapping[str, Any]) -> list[str]:
    slug = model.get("model")
    supported = model.get("codex_supported_reasoning_levels")
    levels = (
        (level for level in supported if isinstance(level, str))
        if isinstance(supported, list)
        else ()
    )
    return list(normalize_codex_reasoning_levels(slug if isinstance(slug, str) else "", levels))


def _preserve_enabled_efforts(source: Mapping[str, Any], target: dict[str, Any]) -> None:
    """Copy user choices only for existing models, bounded by the live catalog."""
    choices = {
        model.get("model"): model.get("enabled_reasoning_efforts")
        for model in source.get("models", [])
        if isinstance(model, dict) and isinstance(model.get("enabled_reasoning_efforts"), list)
    }
    for model in target.get("models", []):
        if not isinstance(model, dict):
            continue
        if model.get("model") not in choices:
            model.pop("enabled_reasoning_efforts", None)
            continue
        enabled = choices[model["model"]]
        model["enabled_reasoning_efforts"] = [
            level for level in _managed_reasoning_levels(model) if level in enabled
        ]


def reconcile_codex_catalog_update(
    current_catalog: Mapping[str, Any],
    proposed_catalog: Mapping[str, Any],
) -> dict[str, Any]:
    """Keep provider-owned Codex metadata authoritative on catalog writes."""
    reconciled = deepcopy(dict(proposed_catalog))
    current_profiles = current_catalog.get("services", {}).get("llm", {}).get("profiles", [])
    proposed_services_raw = reconciled.get("services")
    proposed_services = (
        dict(proposed_services_raw) if isinstance(proposed_services_raw, Mapping) else {}
    )
    reconciled["services"] = proposed_services
    proposed_llm_raw = proposed_services.get("llm")
    proposed_llm = dict(proposed_llm_raw) if isinstance(proposed_llm_raw, Mapping) else {}
    proposed_services["llm"] = proposed_llm
    proposed_profiles = proposed_llm.get("profiles")
    if not isinstance(proposed_profiles, list):
        proposed_profiles = []
        proposed_llm["profiles"] = proposed_profiles
    if not isinstance(current_profiles, list):
        return reconciled

    current_indexes = _managed_profile_indexes(current_profiles)
    proposed_indexes = _managed_profile_indexes(proposed_profiles)
    proposed_index_set = set(proposed_indexes)
    if not current_indexes:
        proposed_llm["profiles"] = [
            profile
            for index, profile in enumerate(proposed_profiles)
            if index not in proposed_index_set
        ]
        return reconciled

    current_profile = deepcopy(dict(current_profiles[current_indexes[0]]))
    proposed_profile = proposed_profiles[proposed_indexes[0]] if proposed_indexes else None
    current_binding = current_profile.get("codex_account_binding")
    proposed_binding = (
        proposed_profile.get("codex_account_binding")
        if isinstance(proposed_profile, Mapping)
        else None
    )
    same_bound_account = (
        isinstance(current_binding, str)
        and bool(current_binding)
        and proposed_binding == current_binding
    )
    requested = (
        _reasoning_efforts(proposed_profile)
        if isinstance(proposed_profile, Mapping) and same_bound_account
        else _reasoning_efforts(current_profile)
    )
    if same_bound_account and isinstance(proposed_profile, Mapping):
        label = proposed_profile.get("user_name")
        if isinstance(label, str) and label.strip():
            current_profile["name"] = current_profile["user_name"] = label.strip()
    named_models = (
        {
            m.get("id"): m.get("user_name")
            for m in (proposed_profile or {}).get("models", [])
            if isinstance(m, dict)
        }
        if same_bound_account
        else {}
    )
    for model in current_profile.get("models", []):
        if not isinstance(model, dict):
            continue
        label = named_models.get(model.get("id"))
        if isinstance(label, str) and label.strip():
            model["name"] = model["user_name"] = label.strip()
        model.pop("reasoning_effort", None)
        slug = model.get("model")
        supported = _managed_reasoning_levels(model)
        model["codex_supported_reasoning_levels"] = supported
        effort = requested.get(slug) if isinstance(slug, str) else None
        if effort in supported:
            model["reasoning_effort"] = effort

    if same_bound_account and isinstance(proposed_profile, Mapping):
        _preserve_enabled_efforts(proposed_profile, current_profile)

    insert_at = proposed_indexes[0] if proposed_indexes else current_indexes[0]
    unmanaged = [
        profile
        for index, profile in enumerate(proposed_profiles)
        if index not in proposed_index_set
    ]
    unmanaged.insert(min(insert_at, len(unmanaged)), current_profile)
    proposed_llm["profiles"] = unmanaged
    return reconciled


def sync_codex_catalog(
    catalog_service: ModelCatalogService,
    snapshot: CatalogSnapshot,
    *,
    account_id: str | None = None,
) -> CatalogSyncResult:
    """Publish the managed Codex profile into the shared model catalog.

    Choosing the active model stays the operator's call. The only automatic
    activation happens when the deployment has no active LLM at all, so a fresh
    install is usable right after sign-in without ever silently replacing a
    model somebody already picked.
    """
    activated = False

    def mutate(catalog: dict[str, Any]) -> None:
        nonlocal activated
        llm = catalog["services"]["llm"]
        profiles = llm.setdefault("profiles", [])
        # OAuth refreshes rebuild managed profiles, so preserve only the user-selected
        # reasoning override by the provider's stable model slug.
        managed_indexes = _managed_profile_indexes(profiles)
        account_binding = _codex_account_binding(account_id) if account_id is not None else None
        existing_profile = profiles[managed_indexes[0]] if managed_indexes else None
        preserve_overrides = account_binding is None or (
            isinstance(existing_profile, Mapping)
            and existing_profile.get("codex_account_binding") == account_binding
        )
        reasoning_efforts = (
            _reasoning_efforts(existing_profile)
            if isinstance(existing_profile, Mapping) and preserve_overrides
            else {}
        )
        profile = _managed_profile(
            snapshot,
            reasoning_efforts,
            account_binding=account_binding,
        )
        if preserve_overrides and isinstance(existing_profile, Mapping):
            _preserve_enabled_efforts(existing_profile, profile)
            label = existing_profile.get("user_name")
            if isinstance(label, str) and label.strip():
                profile["name"] = profile["user_name"] = label.strip()
            names = {
                m.get("id"): m.get("user_name")
                for m in existing_profile.get("models", [])
                if isinstance(m, dict)
            }
            for model in profile["models"]:
                label = names.get(model["id"])
                if isinstance(label, str) and label.strip():
                    model["name"] = model["user_name"] = label.strip()
        if managed_indexes:
            first_index = managed_indexes[0]
            managed_index_set = set(managed_indexes)
            profiles[:] = [
                existing
                for index, existing in enumerate(profiles)
                if index not in managed_index_set
            ]
            profiles.insert(min(first_index, len(profiles)), profile)
        else:
            profiles.append(profile)

        if not profile["models"]:
            return
        current_profile_id = llm.get("active_profile_id")
        if not current_profile_id:
            llm["active_profile_id"] = CODEX_PROFILE_ID
            llm["active_model_id"] = profile["models"][0]["id"]
            activated = True
        elif current_profile_id == CODEX_PROFILE_ID:
            valid_model_ids = {model["id"] for model in profile["models"]}
            if llm.get("active_model_id") not in valid_model_ids:
                llm["active_model_id"] = profile["models"][0]["id"]

    return CatalogSyncResult(catalog=catalog_service.update(mutate), activated=activated)


def remove_codex_catalog(catalog_service: ModelCatalogService) -> dict[str, Any]:
    """Drop the managed Codex profile and never leave a dangling selection."""

    def mutate(catalog: dict[str, Any]) -> None:
        llm = catalog["services"]["llm"]
        current_is_managed = llm.get("active_profile_id") == CODEX_PROFILE_ID
        llm["profiles"] = [
            profile
            for profile in llm.get("profiles", [])
            if profile.get("managed_by") != MANAGED_BY
        ]
        if current_is_managed:
            llm["active_profile_id"] = None
            llm["active_model_id"] = None

    return catalog_service.update(mutate)


class CodexOAuthService:
    """Coordinate independent Codex login, refresh, catalog sync, and logout."""

    _TERMINAL_STATES = {"completed", "cancelled", "expired", "failed"}

    def __init__(
        self,
        store: CodexCredentialStore,
        catalog: CodexModelCatalog,
        model_catalog: ModelCatalogService,
        *,
        oauth_client: CodexOAuthClient | None = None,
        callback_factory: Callable[[str], Awaitable[Any]] | None = None,
        clock: Callable[[], float] = time.time,
        callback_forward_port: int = 3782,
    ) -> None:
        if (
            isinstance(callback_forward_port, bool)
            or not isinstance(callback_forward_port, int)
            or not 1 <= callback_forward_port <= 65535
        ):
            raise ValueError("callback_forward_port must be between 1 and 65535")
        self._store = store
        self._catalog = catalog
        self._model_catalog = model_catalog
        self._callback_forward_port = callback_forward_port
        self._owned_http: httpx.AsyncClient | None = None
        if oauth_client is None:
            self._owned_http = httpx.AsyncClient(timeout=30)
            oauth_client = CodexOAuthClient(self._owned_http)
        self._oauth = oauth_client
        self._callback_factory = callback_factory or self._start_default_callback
        self._clock = clock
        self._operation: _LoginOperation | None = None
        self._last_snapshot: CatalogSnapshot | None = None
        self._operation_lock = asyncio.Lock()
        self._refresh_lock = asyncio.Lock()
        self._catalog_sync_lock = asyncio.Lock()
        self._inference_lock = asyncio.Lock()
        self._active_inferences = 0
        self._logging_out = False

    @staticmethod
    async def _start_default_callback(expected_state: str) -> LoopbackCallback:
        return await LoopbackCallback.start(
            CODEX_CALLBACK_PORTS,
            expected_state=expected_state,
        )

    async def start_login(self) -> dict[str, Any]:
        async with self._operation_lock:
            if self._operation_is_active():
                return self._login_start_payload(self._operation)

            pkce = generate_pkce()
            state_secret = secrets.token_urlsafe(32)
            callback = await self._callback_factory(state_secret)
            redirect_uri = f"http://localhost:{callback.port}{CODEX_CALLBACK_PATH}"
            operation = _LoginOperation(
                operation_id=secrets.token_urlsafe(24),
                state_secret=state_secret,
                pkce=pkce,
                callback=callback,
                redirect_uri=redirect_uri,
                authorize_url=build_authorize_url(
                    redirect_uri=redirect_uri,
                    state=state_secret,
                    pkce=pkce,
                ),
                deadline=self._clock() + CODEX_LOGIN_TIMEOUT_SECONDS,
                expected_generation=self._store.current_generation(),
            )
            self._operation = operation
            operation.task = asyncio.create_task(self._run_login(operation))
            return self._login_start_payload(operation)

    def _login_start_payload(self, operation: _LoginOperation | None) -> dict[str, Any]:
        if operation is None:
            raise CodexAuthError(
                "login_not_started",
                "Codex sign-in has not been started.",
                409,
            )
        callback_port = operation.callback.port
        return {
            "operation_id": operation.operation_id,
            "authorize_url": operation.authorize_url,
            "expires_in": max(0, int(operation.deadline - self._clock())),
            "callback_port": callback_port,
            "callback_forward_port": self._callback_forward_port,
            "redirect_uri": operation.redirect_uri,
            "ssh_forward_command": ssh_forward_command(
                callback_port,
                self._callback_forward_port,
            ),
        }

    def _operation_is_active(self) -> bool:
        operation = self._operation
        return bool(
            operation is not None
            and operation.operation_state not in self._TERMINAL_STATES
            and (operation.task is None or not operation.task.done())
        )

    def awaits_callback_state(self, state: str | None) -> bool:
        """Whether this instance holds the active login that owns ``state``.

        Read without the operation lock: the caller only uses this to pick a
        recipient, and :meth:`receive_callback` revalidates under the lock.
        """
        operation = self._operation
        if operation is None or not self._operation_is_active():
            return False
        return oauth_state_matches(state, operation.state_secret)

    def awaits_callback(self) -> bool:
        """Whether this instance has a login waiting for a browser callback."""
        return self._operation is not None and self._operation_is_active()

    async def receive_callback(
        self,
        code: str | None,
        state: str | None,
        error: str | None,
    ) -> None:
        async with self._operation_lock:
            operation = self._operation
            if operation is None or not self._operation_is_active():
                raise CodexAuthError(
                    "login_not_active",
                    "Codex sign-in is not waiting for a callback.",
                    409,
                )
            if not oauth_state_matches(state, operation.state_secret):
                raise CodexAuthError(
                    "state_mismatch",
                    "Codex sign-in returned an invalid state.",
                    400,
                )
            operation.callback.submit(OAuthCallbackResult(code=code, state=state, error=error))

    async def complete_login_with_callback_url(self, callback_url: str) -> dict[str, Any]:
        """Finish a waiting login from the callback address the user pasted.

        The loopback listener is the normal delivery route; this is the one
        for deployments where the browser can reach the callback address and
        this process cannot. It resolves against *this* account's operation
        rather than every login in the process — the request arrives
        authenticated on the Web origin, so the caller's own pending sign-in
        is the only one they may finish. ``receive_callback`` then applies the
        same state check and hands the code to the same exchange, so PKCE, the
        registered redirect URI and owner binding are unchanged.
        """
        operation = self._operation
        if operation is None or not self._operation_is_active():
            raise CodexAuthError(
                "login_not_active",
                "Codex sign-in is not waiting for a callback.",
                409,
            )
        code, state, error = parse_oauth_callback_url(callback_url, operation.redirect_uri)
        await self.receive_callback(code, state, error)
        return self.public_status()

    async def _run_login(self, operation: _LoginOperation) -> None:
        try:
            callback = await operation.callback.wait(
                timeout=max(0, operation.deadline - self._clock())
            )
            self._validate_callback(callback, operation.state_secret)
            operation.operation_state = "exchanging"
            payload = await self._oauth.exchange_code(
                callback.code,
                operation.redirect_uri,
                operation.pkce.verifier,
            )
            credentials = self._credentials_from_payload(
                payload,
                expected_generation=operation.expected_generation,
            )
            async with self._catalog_sync_lock:
                catalog = self._model_catalog.load()
                profiles = catalog.get("services", {}).get("llm", {}).get("profiles", [])
                managed_indexes = (
                    _managed_profile_indexes(profiles) if isinstance(profiles, list) else []
                )
                committed = self._store.commit_credentials(
                    credentials,
                    expected_generation=operation.expected_generation,
                )
                account_binding = _codex_account_binding(committed.account_id)
                if any(
                    not isinstance(profiles[index], Mapping)
                    or profiles[index].get("codex_account_binding") != account_binding
                    for index in managed_indexes
                ):
                    remove_codex_catalog(self._model_catalog)
            operation.operation_state = "fetching_models"
            # Catalog reads reject another account or credential generation,
            # while retaining this account's last successful client version.
            snapshot = await self._catalog.get(committed, force=True)
            async with self._catalog_sync_lock:
                sync_result = sync_codex_catalog(
                    self._model_catalog,
                    snapshot,
                    account_id=committed.account_id,
                )
            self._last_snapshot = snapshot
            operation.activated = sync_result.activated
            operation.operation_state = "completed"
            from deeptutor.services.llm.failover import REGISTRY as FAILOVER_REGISTRY

            FAILOVER_REGISTRY.clear_disabled()
        except CodexAuthError as exc:
            operation.error_code = exc.code
            if exc.code == "login_cancelled":
                operation.operation_state = "cancelled"
            elif exc.code == "login_timeout":
                operation.operation_state = "expired"
            else:
                operation.operation_state = "failed"
        except asyncio.CancelledError:
            operation.error_code = "login_cancelled"
            operation.operation_state = "cancelled"
        except Exception:
            operation.error_code = "login_failed"
            operation.operation_state = "failed"

    @staticmethod
    def _validate_callback(
        callback: OAuthCallbackResult,
        expected_state: str,
    ) -> None:
        if callback.error is not None:
            code = (
                "authorization_denied"
                if callback.error == "access_denied"
                else "oauth_callback_failed"
            )
            raise CodexAuthError(code, "Codex sign-in was not authorized.", 401)
        if not oauth_state_matches(callback.state, expected_state):
            raise CodexAuthError(
                "state_mismatch",
                "Codex sign-in returned an invalid state.",
                400,
            )
        if not callback.code:
            raise CodexAuthError(
                "authorization_code_missing",
                "Codex sign-in did not return an authorization code.",
                400,
            )

    async def cancel_login(self) -> dict[str, Any]:
        async with self._operation_lock:
            operation = self._operation
            if not self._operation_is_active() or operation is None:
                return self.public_status()
            await operation.callback.cancel()
            await asyncio.sleep(0)
            if operation.task is not None and not operation.task.done():
                operation.task.cancel()
            task = operation.task
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        return self.public_status()

    async def refresh_models(self) -> dict[str, Any]:
        return await self._refresh_models(
            CODEX_AUTO_REFRESH_INTERVAL_SECONDS, CODEX_AUTO_REFRESH_FAILURE_BACKOFF_SECONDS
        )

    async def _refresh_models(
        self, interval: int, backoff: int, expected_generation: int | None = None
    ) -> dict[str, Any]:
        async with self._catalog_sync_lock:
            attempted_at = int(self._clock())
            generation = self._store.current_generation()
            if expected_generation is not None and generation != expected_generation:
                raise self._store._generation_changed()
            attempt_generation = generation
            try:
                token = await self.get_token(expected_generation=expected_generation)
                attempt_generation = token.generation
                credentials = self._store.load_credentials()
                if credentials is None or credentials.generation != attempt_generation:
                    raise self._store._generation_changed()
                snapshot = await self._catalog.get(credentials, force=True)
                # Always acquire model_catalog lock BEFORE store lock (same lock order as
                # set_reasoning_effort) to prevent cross-process AB-BA deadlocks, and
                # publish the latest durable cache snapshot so concurrent refreshes never
                # overwrite a newer managed profile with an older response.
                with self._model_catalog._interprocess_lock():
                    with self._store._locked():
                        if self._store._read_state_unlocked()["generation"] != attempt_generation:
                            raise self._store._generation_changed()
                        durable_payload = self._store._read_json(
                            self._store.catalog_cache_path,
                            code="catalog_corrupt",
                            message="Stored Codex model data is invalid.",
                        )
                        publish_snapshot = snapshot
                        if durable_payload is not None:
                            durable = CatalogSnapshot.from_dict(durable_payload)
                            if durable.generation == attempt_generation and durable.models_valid:
                                publish_snapshot = durable
                        sync_codex_catalog(
                            self._model_catalog, publish_snapshot, account_id=credentials.account_id
                        )
                        self._last_snapshot = publish_snapshot
                self._store.record_catalog_refresh_result(
                    generation=attempt_generation,
                    attempted_at=attempted_at,
                    next_refresh_at=attempted_at + interval,
                    succeeded=True,
                    error_code=None,
                    client_version=publish_snapshot.client_version,
                    version_source=publish_snapshot.version_source,
                )
            except Exception as exc:
                if isinstance(exc, CodexAuthError) and exc.code in {
                    "catalog_unauthorized",
                    "catalog_forbidden",
                }:
                    self._last_snapshot = None
                if not (isinstance(exc, CodexAuthError) and exc.code == "generation_changed"):
                    with suppress(CodexAuthError, OSError):
                        self._store.record_catalog_refresh_result(
                            generation=attempt_generation,
                            attempted_at=attempted_at,
                            next_refresh_at=attempted_at + backoff,
                            succeeded=False,
                            error_code=exc.code
                            if isinstance(exc, CodexAuthError)
                            else "catalog_refresh_failed",
                        )
                raise
            return self.public_status()

    async def refresh_models_if_due(
        self,
        *,
        min_interval_seconds: int = CODEX_AUTO_REFRESH_INTERVAL_SECONDS,
        failure_backoff_seconds: int = CODEX_AUTO_REFRESH_FAILURE_BACKOFF_SECONDS,
        lease_owner: str = "scheduler",
    ) -> bool:
        owner = f"{lease_owner}:{secrets.token_hex(16)}"
        acquired = False
        try:
            credentials = self._store.load_credentials()
            if credentials is None or self._store.authentication_rejected(credentials.generation):
                return False
            now = int(self._clock())
            snapshot = self._status_snapshot(credentials)
            acquired = self._store.try_acquire_catalog_refresh_lease(
                owner,
                now,
                CODEX_AUTO_REFRESH_LEASE_SECONDS,
                credentials.generation,
                min_interval_seconds=min_interval_seconds,
                snapshot_fetched_at=snapshot.fetched_at if snapshot is not None else None,
            )
            if not acquired:
                return False
            await self._refresh_models(
                min_interval_seconds, failure_backoff_seconds, credentials.generation
            )
            return True
        except Exception:
            return False
        finally:
            if acquired:
                self._store.release_catalog_refresh_lease(owner)

    async def get_token(self, *, expected_generation: int | None = None) -> CodexToken:
        async with self._refresh_lock:
            credentials = self._store.load_credentials()
            if credentials is None:
                raise CodexAuthError(
                    "authentication_required",
                    "Sign in to Codex before using this model.",
                    401,
                )
            if expected_generation is not None and credentials.generation != expected_generation:
                raise self._store._generation_changed()
            if self._store.authentication_rejected(credentials.generation):
                # A refresh was rejected — the stored session no
                # longer refreshes (revoked, de-authorized). Fail fast with a
                # terminal error instead of asking the token endpoint again
                # on this turn, after a cooldown, or after restart (#1454).
                raise CodexAuthError(
                    "authentication_required",
                    "Codex sign-in could not be renewed. Sign in to Codex again.",
                    401,
                )
            if credentials.expires_at - int(self._clock()) > 300:
                return credentials.public_token()
            refreshed = await self._refresh_credentials(credentials)
            return refreshed.public_token()

    def profile_matches_current_account(self, profile: Mapping[str, Any]) -> bool:
        credentials = self._store.load_credentials()
        return bool(
            credentials is not None
            and profile.get("managed_by") == MANAGED_BY
            and profile.get("codex_account_binding")
            == _codex_account_binding(credentials.account_id)
        )

    def validate_runtime_profile(
        self,
        token: CodexToken,
        model_slug: str,
        reasoning_effort: str | None = None,
    ) -> None:
        """Reject a model config that no longer belongs to the loaded token.

        ``reasoning_effort`` is accepted for call compatibility and
        deliberately unused — see the membership check below.
        """
        del reasoning_effort
        credentials = self._store.load_credentials()
        catalog = self._model_catalog.load()
        profiles = catalog.get("services", {}).get("llm", {}).get("profiles", [])
        managed_indexes = _managed_profile_indexes(profiles) if isinstance(profiles, list) else []
        profile = profiles[managed_indexes[0]] if managed_indexes else None
        if (
            credentials is None
            or credentials.generation != token.generation
            or credentials.account_id != token.account_id
            or not isinstance(profile, Mapping)
        ):
            raise _stale_codex_config()

        # Only a binding that is PRESENT and different is an account switch.
        # Profiles published before this key existed carry none at all, and
        # reading absence as a mismatch would lock every account that signed in
        # before it shipped out of Codex until they re-ran "Refresh models".
        binding = profile.get("codex_account_binding")
        if binding is not None and binding != _codex_account_binding(token.account_id):
            raise _stale_codex_config()

        # Membership only. ``reasoning_effort`` is a per-request knob, not part
        # of the identity that ties a config to a token: a caller that varies it
        # for one turn is making a legal request, not presenting a stale config.
        for model in profile.get("models", []):
            if isinstance(model, Mapping) and model.get("model") == model_slug:
                return
        raise _stale_codex_config()

    async def _refresh_credentials(
        self,
        credentials: CodexCredentials,
    ) -> CodexCredentials:
        try:
            payload = await self._oauth.refresh(credentials.refresh_token)
        except CodexAuthError as exc:
            # Only a rejected refresh grant means the user must sign in again.
            # Transport failures and provider 5xx responses are transient.
            if exc.code == "token_refresh_rejected":
                self._store.mark_authentication_rejected(credentials.generation)
            raise
        refreshed = self._credentials_from_payload(
            payload,
            expected_generation=credentials.generation,
            fallback=credentials,
        )
        if refreshed.account_id != credentials.account_id:
            raise CodexAuthError(
                "account_changed",
                "Codex authentication returned a different account.",
                409,
            )
        committed = self._store.commit_credentials(
            refreshed,
            expected_generation=credentials.generation,
        )
        # Generation matching invalidates model data without discarding the
        # same account's successful catalog client version.
        return committed

    async def recover_after_unauthorized(self, generation: int) -> None:
        async with self._refresh_lock:
            credentials = self._store.load_credentials()
            if credentials is None:
                raise CodexAuthError(
                    "authentication_required",
                    "Sign in to Codex before using this model.",
                    401,
                )
            if credentials.generation != generation:
                return
            if self._store.authentication_rejected(generation):
                raise CodexAuthError(
                    "authentication_required",
                    "Codex sign-in could not be renewed. Sign in to Codex again.",
                    401,
                )
            await self._refresh_credentials(credentials)

    @asynccontextmanager
    async def inference_guard(self) -> AsyncIterator[None]:
        async with self._inference_lock:
            if self._logging_out:
                raise CodexAuthError(
                    "logout_in_progress",
                    "Codex sign-out is in progress.",
                    409,
                )
            self._active_inferences += 1
        try:
            yield
        finally:
            async with self._inference_lock:
                self._active_inferences -= 1

    async def logout(self) -> dict[str, Any]:
        async with self._inference_lock:
            if self._active_inferences:
                raise CodexAuthError(
                    "inference_in_progress",
                    "Stop active Codex generation before signing out.",
                    409,
                )
            self._logging_out = True
        try:
            await self.cancel_login()
            async with self._catalog_sync_lock:
                # Atomically detach credentials and advance generation before awaiting
                # remote revocation so a concurrent token rotation in another process
                # cannot race with clear_credentials or resurrect the signed-out session.
                detached = self._store.detach_credentials()
                try:
                    remove_codex_catalog(self._model_catalog)
                    try:
                        await self._catalog.invalidate()
                    except Exception:
                        pass
                    self._last_snapshot = None
                    self._operation = None
                finally:
                    if detached is not None:
                        try:
                            await self._oauth.revoke(detached)
                        except Exception as exc:
                            # Never log credential material: record only the error
                            # kind and status so operators know the remote token
                            # may still be valid.
                            logger.warning(
                                "Codex token revocation failed during logout; the "
                                "remote token may still be valid (error=%s, http_status=%s)",
                                getattr(exc, "code", None) or type(exc).__name__,
                                getattr(exc, "http_status", None),
                            )
                return self.public_status()
        finally:
            async with self._inference_lock:
                self._logging_out = False

    async def set_reasoning_effort(
        self,
        model_slug: str,
        reasoning_effort: str | None,
        *,
        enabled_reasoning_efforts: list[str] | None = None,
    ) -> dict[str, Any]:
        async with self._catalog_sync_lock:

            def mutate(catalog: dict[str, Any]) -> None:
                profiles = catalog["services"]["llm"].get("profiles", [])
                managed_indexes = _managed_profile_indexes(profiles)
                if not managed_indexes:
                    raise CodexAuthError(
                        "codex_catalog_unavailable",
                        "Sign in to Codex before changing reasoning effort.",
                        409,
                    )
                profile = profiles[managed_indexes[0]]
                account_binding = profile.get("codex_account_binding")
                credentials = self._store.load_credentials()
                if (
                    not isinstance(account_binding, str)
                    or credentials is None
                    or account_binding != _codex_account_binding(credentials.account_id)
                ):
                    raise CodexAuthError(
                        "codex_catalog_unavailable",
                        "Refresh Codex models before changing reasoning effort.",
                        409,
                    )
                for model in profile.get("models", []):
                    if not isinstance(model, dict) or model.get("model") != model_slug:
                        continue
                    supported = _managed_reasoning_levels(model)
                    if reasoning_effort is not None and reasoning_effort not in supported:
                        raise CodexAuthError(
                            "reasoning_effort_unsupported",
                            "The selected Codex model does not support that reasoning effort.",
                            422,
                        )
                    model["codex_supported_reasoning_levels"] = supported
                    if enabled_reasoning_efforts is not None:
                        from deeptutor.core.reasoning_efforts import VALID_REASONING_EFFORTS

                        if any(
                            level not in supported or level not in VALID_REASONING_EFFORTS
                            for level in enabled_reasoning_efforts
                        ):
                            raise CodexAuthError(
                                "reasoning_effort_unsupported",
                                "The selected levels are not supported.",
                                422,
                            )
                        model["enabled_reasoning_efforts"] = list(
                            dict.fromkeys(enabled_reasoning_efforts)
                        )
                        return
                    # The legacy API explicitly selects a fixed default again.
                    model.pop("enabled_reasoning_efforts", None)
                    if reasoning_effort is None:
                        model.pop("reasoning_effort", None)
                    else:
                        model["reasoning_effort"] = reasoning_effort
                    return
                raise CodexAuthError(
                    "codex_model_not_found",
                    "The selected model is not part of this Codex account.",
                    404,
                )

            self._model_catalog.update(mutate)
            return self.public_status()

    def public_status(self) -> dict[str, Any]:
        operation = self._operation
        credentials: CodexCredentials | None = None
        storage_error: str | None = None
        try:
            credentials = self._store.load_credentials()
            if credentials is not None and self._store.authentication_rejected(
                credentials.generation
            ):
                storage_error = "authentication_required"
        except CodexAuthError as exc:
            storage_error = exc.code

        active_operation = self._operation_is_active()
        if active_operation:
            connection = "authorizing"
        elif storage_error is not None:
            connection = "error"
        elif credentials is not None:
            connection = "connected"
        elif operation is not None and operation.operation_state == "failed":
            connection = "error"
        else:
            connection = "disconnected"

        snapshot = self._status_snapshot(credentials)
        try:
            refresh_state = self._store.load_catalog_refresh_state() if credentials else {}
        except CodexAuthError:
            refresh_state = {}
        return {
            "catalog_client_version": (snapshot.client_version if snapshot else None)
            or refresh_state.get("catalog_client_version"),
            "catalog_version_source": (snapshot.version_source if snapshot else None)
            or refresh_state.get("catalog_version_source"),
            "catalog_last_attempt_at": refresh_state.get("catalog_last_attempt_at"),
            "catalog_last_error_code": refresh_state.get("catalog_last_error_code"),
            "catalog_next_refresh_at": refresh_state.get("catalog_next_refresh_at"),
            "connection": connection,
            "operation_id": operation.operation_id if operation is not None else None,
            "operation_state": (operation.operation_state if operation is not None else None),
            "authorize_url": (
                operation.authorize_url if active_operation and operation is not None else None
            ),
            "expires_in": (
                max(0, int(operation.deadline - self._clock()))
                if active_operation and operation is not None
                else None
            ),
            "callback_port": (operation.callback.port if operation is not None else None),
            "callback_forward_port": (
                self._callback_forward_port if operation is not None else None
            ),
            "redirect_uri": operation.redirect_uri if operation is not None else None,
            "model_count": len(snapshot.models) if snapshot is not None else 0,
            "catalog_source": snapshot.source if snapshot is not None else None,
            "catalog_fetched_at": (snapshot.fetched_at if snapshot is not None else None),
            "active_model": self._active_codex_model(),
            "models": self._reasoning_effort_models(credentials),
            "activated": (operation.activated if operation is not None else False),
            "error_code": (
                storage_error or (operation.error_code if operation is not None else None)
            ),
        }

    def signed_in_models(self) -> list[str]:
        """The signed-in account's models from its saved catalog. Sends nothing."""
        credentials = self._store.load_credentials()
        if credentials is None or self._store.authentication_rejected(credentials.generation):
            raise CodexAuthError("authentication_required", "Sign in to Codex first.", 401)
        snapshot = self._status_snapshot(credentials)
        return [model.slug for model in snapshot.models] if snapshot else []

    def _status_snapshot(
        self,
        credentials: CodexCredentials | None,
    ) -> CatalogSnapshot | None:
        if credentials is None:
            return None
        try:
            payload = self._store.load_catalog_cache()
        except CodexAuthError:
            self._last_snapshot = None
            return None
        if payload is None:
            # If a real cache file previously existed on disk and was cleared/unlinked,
            # do not serve a stale in-memory copy. Keep in-memory fallback only for
            # non-persisting test doubles (e.g. FakeCatalog) that never wrote a file.
            if getattr(self, "_last_snapshot_persisted", False):
                self._last_snapshot = None
                self._last_snapshot_persisted = False
                return None
            snapshot = self._last_snapshot
            if snapshot is not None and snapshot.generation == credentials.generation:
                return snapshot
            return None
        try:
            cached = CatalogSnapshot.from_dict(payload)
        except CodexAuthError:
            self._last_snapshot = None
            self._last_snapshot_persisted = False
            return None
        if not cached.models_valid or cached.generation != credentials.generation:
            self._last_snapshot = None
            self._last_snapshot_persisted = False
            return None
        self._last_snapshot = cached
        self._last_snapshot_persisted = True
        return cached

    def _active_codex_model(self) -> str | None:
        """Report the active model only while Codex itself is the active profile.

        Reporting the deployment-wide active model here would tell the operator
        "Codex is active: deepseek-chat" whenever another provider is selected.
        """
        catalog = self._model_catalog.load()
        llm = catalog.get("services", {}).get("llm", {})
        if llm.get("active_profile_id") != CODEX_PROFILE_ID:
            return None
        model = self._model_catalog.get_active_model(catalog, "llm")
        if model is None:
            return None
        value = model.get("model")
        return value if isinstance(value, str) and value else None

    def _reasoning_effort_models(
        self,
        credentials: CodexCredentials | None,
    ) -> list[dict[str, Any]]:
        catalog = self._model_catalog.load()
        profiles = catalog.get("services", {}).get("llm", {}).get("profiles", [])
        if not isinstance(profiles, list):
            return []
        managed_indexes = _managed_profile_indexes(profiles)
        if not managed_indexes:
            return []
        profile = profiles[managed_indexes[0]]
        account_binding = profile.get("codex_account_binding")
        if (
            not isinstance(account_binding, str)
            or credentials is None
            or account_binding != _codex_account_binding(credentials.account_id)
        ):
            return []
        models = profile.get("models", [])
        if not isinstance(models, list):
            return []

        result: list[dict[str, Any]] = []
        for model in models:
            if not isinstance(model, Mapping):
                continue
            slug = model.get("model")
            if not isinstance(slug, str) or not slug:
                continue
            name = model.get("name")
            levels = _managed_reasoning_levels(model)
            effort = model.get("reasoning_effort")
            result.append(
                {
                    "model": slug,
                    "name": name if isinstance(name, str) and name else slug,
                    "supported_reasoning_levels": levels,
                    "reasoning_effort": effort if isinstance(effort, str) else None,
                    **(
                        {"enabled_reasoning_efforts": model["enabled_reasoning_efforts"]}
                        if isinstance(model.get("enabled_reasoning_efforts"), list)
                        else {}
                    ),
                }
            )
        return result

    def _credentials_from_payload(
        self,
        payload: dict[str, Any],
        *,
        expected_generation: int,
        fallback: CodexCredentials | None = None,
    ) -> CodexCredentials:
        access_token = self._required_token(
            payload.get("access_token"),
            fallback.access_token if fallback is not None else None,
        )
        refresh_token = self._required_token(
            payload.get("refresh_token"),
            fallback.refresh_token if fallback is not None else None,
        )
        id_token = self._required_token(
            payload.get("id_token"),
            fallback.id_token if fallback is not None else None,
        )

        account_id = self._first_nonempty_string(
            payload.get("account_id"),
            payload.get("chatgpt_account_id"),
        )
        expires_at = self._positive_int(payload.get("expires_at"))

        id_claims = self._decode_jwt_claims(id_token)
        access_claims = self._decode_jwt_claims(access_token)

        account_id = account_id or id_claims.account_id or access_claims.account_id
        # Prefer the access token's expiry over the ID token's: OIDC ID tokens
        # are short-lived (~1 hour) while Codex access tokens remain valid for
        # days, so using id_token.exp triggers unnecessary hourly refreshes.
        expires_at = expires_at or access_claims.expires_at
        if expires_at is None:
            expires_in = self._positive_int(payload.get("expires_in"))
            if expires_in is not None:
                expires_at = int(self._clock()) + expires_in
        if expires_at is None:
            expires_at = id_claims.expires_at

        if account_id is None and fallback is not None:
            account_id = fallback.account_id
        if expires_at is None and fallback is not None:
            expires_at = fallback.expires_at
        if account_id is None or expires_at is None:
            raise CodexAuthError(
                "token_response_invalid",
                "Codex returned incomplete authentication data.",
                502,
            )

        return CodexCredentials(
            schema_version=1,
            access_token=access_token,
            refresh_token=refresh_token,
            id_token=id_token,
            account_id=account_id,
            expires_at=expires_at,
            generation=expected_generation,
        )

    @staticmethod
    def _required_token(value: object, fallback: str | None) -> str:
        if isinstance(value, str) and value:
            return value
        if fallback:
            return fallback
        raise CodexAuthError(
            "token_response_invalid",
            "Codex returned incomplete authentication data.",
            502,
        )

    @staticmethod
    def _first_nonempty_string(*values: object) -> str | None:
        for value in values:
            if isinstance(value, str) and value:
                return value
        return None

    @staticmethod
    def _positive_int(value: object) -> int | None:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            return None
        return value

    @staticmethod
    def _decode_jwt_claims(token: str) -> TokenClaims:
        try:
            return decode_codex_jwt(token)
        except CodexAuthError:
            return TokenClaims(expires_at=None, account_id=None)


_SERVICE_INSTANCES: dict[str, CodexOAuthService] = {}
_RELOCATED_SECRET_ROOTS: set[str] = set()


def _codex_user_root() -> Path:
    """Resolve the user root of the account that owns the caller's scope.

    A Codex token is issued against one person's ChatGPT plan. Resolving other
    users to the administrator's root would run a whole deployment on a single
    subscription, so every account signs in for itself or does not use Codex.
    Owner resolution is what keeps that true while still letting a partner —
    a synthetic user with a workspace but no account — inherit the login of
    the person who owns it (#711).

    This is where the store used to live; :func:`_codex_secrets_root` is where
    it lives now, and this is only the location it is relocated from.
    """
    from deeptutor.multi_user.paths import get_owner_path_service

    return get_owner_path_service().get_user_root().resolve()


def _codex_secrets_root() -> Path:
    """Resolve the owner's secret root, moving an older login into it on first use.

    For a non-admin account the user root of :func:`_codex_user_root` sits
    inside the workspace subtree the sandbox runner mounts, so a refresh token
    stored there was readable by every other account's ``exec`` (the admin's own
    root was never mounted — only ``data/user/workspace`` is). ``data/system``
    is mounted for nobody, so the store now lives under the owner's directory
    there instead, keyed by the same owner resolution as before.
    """
    from deeptutor.multi_user.paths import get_owner_secrets_dir

    secrets_root = get_owner_secrets_dir()
    key = str(secrets_root)
    if key not in _RELOCATED_SECRET_ROOTS:
        # Memoised only on success: a relocation that failed (a permission
        # problem, say) leaves the token in the exposed location, and retrying
        # on the next resolution is strictly better than deciding once per
        # process that the move is done.
        if _relocate_legacy_store(_codex_user_root(), secrets_root):
            _RELOCATED_SECRET_ROOTS.add(key)
    return secrets_root


def _relocate_legacy_store(user_root: Path, secrets_root: Path) -> bool:
    """Move a login out of the sandbox-visible tree by rename, never by copy.

    A copy would leave the plaintext refresh token exactly where the exposure
    was, so this relocates the whole store directory or does nothing at all: a
    login already at the safe location wins, and the stale one is reported for
    an operator to remove by hand, mirroring
    :func:`~deeptutor.multi_user.paths.migrate_legacy_multi_user_tree`.

    Returns whether the legacy location is now settled — i.e. whether there is
    nothing left to retry.
    """
    legacy = CodexCredentialStore(user_root)
    target = CodexCredentialStore(secrets_root).root
    try:
        # The legacy tree is inside a subtree other accounts' sandboxed exec can
        # write. Checking only the leaf is not enough: a symlinked ``private/``
        # would make this relocate *another* account's store into this owner's
        # secrets dir, where the server would then use it as their login.
        legacy.assert_safe_location()
    except CodexAuthError:
        logger.warning(
            "Refusing to relocate Codex credentials: %s is not a plain directory",
            legacy.root,
        )
        return True  # nothing we will ever move; do not retry
    if not legacy.root.is_dir():
        return True
    if target.exists():
        logger.warning(
            "Codex credentials already exist at %s; the sandbox-visible copy at "
            "%s was left untouched and should be removed by hand",
            target,
            legacy.root,
        )
        return True
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(legacy.root), str(target))
    except OSError:
        # A failed copy leaves a partial target and an intact source; a failed
        # source cleanup leaves a complete target. Only the former is safe to
        # discard, and the credential file is what tells the two apart.
        if legacy.credentials_path.exists():
            shutil.rmtree(target, ignore_errors=True)
        logger.warning("Could not relocate Codex credentials %s -> %s", legacy.root, target)
        return False
    logger.info("Relocated Codex credentials out of the sandbox-visible tree: %s", target)
    return True


def _owner_model_catalog_service() -> ModelCatalogService:
    """The catalog a sign-in publishes its managed profile into.

    Deliberately NOT :func:`get_model_catalog_service`, which resolves an
    ordinary user to the *administrator's* catalog: a non-admin sign-in would
    then write their personal Codex profile into the shared catalog, where it
    would show up in the administrator's model list and in every other user's
    resolution path. Owner scope keys this to the same account as the
    credential store, so a login and its profile can never land in different
    places (#781).
    """
    from deeptutor.multi_user.personal_models import owner_catalog_service

    return owner_catalog_service()


def get_codex_oauth_service() -> CodexOAuthService:
    secrets_root = _codex_secrets_root()
    key = str(secrets_root)
    service = _SERVICE_INSTANCES.get(key)
    if service is None:
        callback_forward_port = load_system_settings()["frontend_port"]
        store = CodexCredentialStore(secrets_root)
        http = httpx.AsyncClient(timeout=30)
        catalog = CodexModelCatalog(store, http=http)
        service = CodexOAuthService(
            store,
            catalog,
            _owner_model_catalog_service(),
            oauth_client=CodexOAuthClient(http),
            callback_forward_port=callback_forward_port,
        )
        _SERVICE_INSTANCES[key] = service
    return service


async def deliver_codex_oauth_callback(
    code: str | None,
    state: str | None,
    error: str | None,
) -> None:
    """Hand a browser OAuth callback to whichever login is awaiting it.

    The browser reaches ``/auth/callback`` on its own loopback address — the
    far end of the user's tunnel — not on the DeepTutor Web origin, so the
    request carries no session and the per-user service instance behind
    :func:`get_codex_oauth_service` cannot be resolved from it. Resolving it
    anyway would land every callback on the default root and strand every
    non-administrator mid-login.

    The OAuth ``state`` is the identity instead: it is a secret this process
    minted for exactly one login, and it is compared in constant time. That is
    already the trust model the loopback listener uses.
    """
    for service in list(_SERVICE_INSTANCES.values()):
        if service.awaits_callback_state(state):
            await service.receive_callback(code, state, error)
            return
    if any(service.awaits_callback() for service in list(_SERVICE_INSTANCES.values())):
        raise CodexAuthError(
            "state_mismatch",
            "Codex sign-in returned an invalid state.",
            400,
        )
    raise CodexAuthError(
        "login_not_active",
        "Codex sign-in is not waiting for a callback.",
        409,
    )


__all__ = [
    "CODEX_PROFILE_ID",
    "MANAGED_BY",
    "CatalogSyncResult",
    "CodexOAuthService",
    "codex_model_id",
    "deliver_codex_oauth_callback",
    "get_codex_oauth_service",
    "reconcile_codex_catalog_update",
    "remove_codex_catalog",
    "ssh_forward_command",
    "sync_codex_catalog",
]
