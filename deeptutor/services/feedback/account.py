"""The GitHub account a person sends feedback with.

Each account connects through GitHub's device flow, which needs neither a
callback address nor a client secret, so it works the same on a laptop, in the
desktop app and on a private server. The credential goes from GitHub to this
installation and stays there, one owner-only file per DeepTutor account.

The app may read and write issues in DeepTutor's own repository and nothing else.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import time
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ValidationError

from deeptutor.services.codex_auth.contracts import CodexAuthError
from deeptutor.services.codex_auth.storage import _atomic_write_json
from deeptutor.services.github_copilot_auth import (
    DEFAULT_GITHUB_ACCESS_TOKEN_URL,
    DEFAULT_GITHUB_DEVICE_CODE_URL,
    DEFAULT_GITHUB_USER_URL,
    USER_AGENT,
    _fetch_github_account_id,
    _request_device_code,
)
from deeptutor.services.github_copilot_storage import (
    get_owner_secrets_root,
    locked_private_directory,
)

# The public id of DeepTutor's GitHub App. Without one, feedback still opens a
# filled-in form on github.com.
GITHUB_APP_CLIENT_ID = "Iv23liOcKyjwkFfkviwH"
_DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
_EXPIRY_MARGIN_SECONDS = 60.0
_CONNECT_RETRY_DELAYS = (0.3, 0.6, 1.0, 1.5)
_NAME_LOOKUP_SECONDS = 8.0

ConnectionState = Literal["disconnected", "waiting", "connected"]
ConnectionProblem = Literal["expired", "denied"]


class FeedbackError(RuntimeError):
    """A failure the page explains by ``code``."""

    def __init__(self, code: str, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class AccountStatus(BaseModel):
    """What the page may know about the connection; never the credential."""

    available: bool
    state: ConnectionState = "disconnected"
    login: str = ""
    user_code: str = ""
    verification_uri: str = ""
    interval: int = 0
    problem: ConnectionProblem | None = None


class _Pending(BaseModel):
    device_code: str
    user_code: str
    verification_uri: str
    interval: int
    expires_at: float
    next_poll_at: float


class _Stored(BaseModel):
    login: str = ""
    access: str = ""
    access_expires_at: float | None = None
    refresh: str = ""
    pending: _Pending | None = None


def client_id() -> str:
    return os.environ.get("DEEPTUTOR_FEEDBACK_GITHUB_CLIENT_ID", "").strip() or GITHUB_APP_CLIENT_ID


class GitHubClient(httpx.AsyncClient):
    """Tries again when no connection was made, as happens behind an unsteady proxy.

    Nothing was sent in that case, so repeating cannot file an issue twice.
    """

    async def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        for delay in _CONNECT_RETRY_DELAYS:
            try:
                return await super().send(request, **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError):
                await asyncio.sleep(delay)
        return await super().send(request, **kwargs)


def github_client() -> httpx.AsyncClient:
    return GitHubClient(
        timeout=httpx.Timeout(20.0, connect=6.0),
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT},
    )


def _unreachable(exc: Exception) -> FeedbackError:
    return FeedbackError("github_unreachable", f"GitHub did not answer: {type(exc).__name__}")


def _reconnect() -> FeedbackError:
    return FeedbackError("github_reconnect", "Connect your GitHub account again.", 409)


class FeedbackAccount:
    """One DeepTutor account's GitHub connection.

    Waiting for approval is a stored state that the page polls, not a running
    task, so any worker can answer and a restart loses nothing. The lock covers
    file access only. When two requests race on GitHub, the slower one finds the
    file changed and reports what is there.
    """

    def __init__(self, owner_root: Path) -> None:
        self._owner_root = owner_root
        self._root = owner_root / "private" / "github-feedback"
        self._path = self._root / "account.v1.json"

    def _read_unlocked(self) -> _Stored:
        try:
            return _Stored.model_validate_json(self._path.read_text(encoding="utf-8"))
        except (FileNotFoundError, UnicodeDecodeError, ValidationError):
            return _Stored()

    def _read(self) -> _Stored:
        try:
            with locked_private_directory(self._owner_root, self._root, self._path):
                return self._read_unlocked()
        except (CodexAuthError, OSError) as exc:
            raise FeedbackError(
                "storage_failed", "The GitHub connection could not be read.", 500
            ) from exc

    def _replace(self, expected: _Stored, new: _Stored) -> bool:
        """Write *new* unless another request changed the file since *expected*."""
        try:
            with locked_private_directory(self._owner_root, self._root, self._path):
                if self._read_unlocked() != expected:
                    return False
                _atomic_write_json(self._path, new.model_dump())
                return True
        except (CodexAuthError, OSError) as exc:
            raise FeedbackError(
                "storage_failed", "The GitHub connection could not be saved.", 500
            ) from exc

    @staticmethod
    def _public(stored: _Stored, problem: ConnectionProblem | None = None) -> AccountStatus:
        if stored.access:
            return AccountStatus(available=True, state="connected", login=stored.login)
        pending = stored.pending
        if pending and pending.expires_at > time.time():
            return AccountStatus(
                available=True,
                state="waiting",
                user_code=pending.user_code,
                verification_uri=pending.verification_uri,
                interval=pending.interval,
            )
        return AccountStatus(available=True, problem=problem or ("expired" if pending else None))

    def status(self) -> AccountStatus:
        return self._public(self._read()) if client_id() else AccountStatus(available=False)

    async def named_status(self) -> AccountStatus:
        """The status, looking up the name when that failed while connecting."""
        current = await asyncio.to_thread(self.status)
        if current.state != "connected" or current.login:
            return current
        stored = self._read()
        try:
            async with asyncio.timeout(_NAME_LOOKUP_SECONDS), github_client() as client:
                login = await self._login_name(client, stored.access)
        except TimeoutError:
            return current
        if login:
            self._replace(stored, stored.model_copy(update={"login": login}))
        return self.status()

    def disconnect(self) -> AccountStatus:
        try:
            with locked_private_directory(self._owner_root, self._root, self._path):
                self._path.unlink(missing_ok=True)
        except (CodexAuthError, OSError) as exc:
            raise FeedbackError(
                "storage_failed", "The GitHub connection could not be removed.", 500
            ) from exc
        return self.status()

    async def connect(self) -> AccountStatus:
        """Ask GitHub for a code to show, or show the one still waiting."""
        if not client_id():
            raise FeedbackError("github_unavailable", "This installation cannot sign in.", 409)
        stored = self._read()
        current = self._public(stored)
        if current.state != "disconnected":
            return current
        try:
            async with github_client() as client:
                prompt = await _request_device_code(
                    client,
                    client_id=client_id(),
                    device_code_url=DEFAULT_GITHUB_DEVICE_CODE_URL,
                    scope="",
                )
        except (httpx.HTTPError, ValueError, RuntimeError) as exc:
            raise _unreachable(exc) from exc
        now = time.time()
        self._replace(
            stored,
            _Stored(
                pending=_Pending(
                    device_code=prompt.device_code,
                    user_code=prompt.user_code,
                    verification_uri=prompt.verification_uri,
                    interval=prompt.interval,
                    expires_at=now + prompt.expires_in,
                    next_poll_at=now + prompt.interval,
                )
            ),
        )
        return self.status()

    async def poll(self) -> AccountStatus:
        """Ask GitHub once whether the code was approved, no faster than it allows."""
        stored = self._read()
        pending = stored.pending
        now = time.time()
        if pending is None or pending.expires_at <= now or pending.next_poll_at > now:
            return self._public(stored)
        claimed = stored.model_copy(
            update={"pending": pending.model_copy(update={"next_poll_at": now + pending.interval})}
        )
        if not self._replace(stored, claimed):
            return self.status()

        try:
            async with github_client() as client:
                payload = await self._token_request(
                    client, grant_type=_DEVICE_GRANT, device_code=pending.device_code
                )
                access = str(payload.get("access_token") or "")
                login = await self._login_name(client, access) if access else ""
        except (httpx.HTTPError, ValueError) as exc:
            raise _unreachable(exc) from exc

        if access:
            self._replace(claimed, self._from_payload(payload, login))
            return self.status()
        error = payload.get("error")
        if error == "authorization_pending":
            return self._public(claimed)
        if error == "slow_down":
            interval = pending.interval + 5
            slower = pending.model_copy(
                update={"interval": interval, "next_poll_at": time.time() + interval}
            )
            self._replace(claimed, _Stored(pending=slower))
            return self.status()
        if not self._replace(claimed, _Stored()):
            return self.status()
        return self._public(_Stored(), "denied" if error == "access_denied" else "expired")

    async def access_token(self) -> str:
        """A token GitHub accepts now, renewing the stored one when it has run out."""
        stored = self._read()
        if not stored.access:
            raise _reconnect()
        expires_at = stored.access_expires_at
        if expires_at is None or expires_at > time.time() + _EXPIRY_MARGIN_SECONDS:
            return stored.access
        try:
            async with github_client() as client:
                payload = await self._token_request(
                    client, grant_type="refresh_token", refresh_token=stored.refresh
                )
        except (httpx.HTTPError, ValueError) as exc:
            raise _unreachable(exc) from exc
        if payload.get("access_token"):
            renewed = self._from_payload(payload, stored.login)
            self._replace(stored, renewed)
            return renewed.access
        return self._reject(stored)

    def reject(self, access: str) -> None:
        """Forget a credential GitHub no longer accepts."""
        stored = self._read()
        if stored.access == access:
            self._replace(stored, _Stored())

    def _reject(self, stored: _Stored) -> str:
        # GitHub spends a refresh token on first use, so a refusal can also mean
        # that another request renewed the credential a moment ago.
        if self._replace(stored, _Stored()):
            raise _reconnect()
        current = self._read()
        if not current.access:
            raise _reconnect()
        return current.access

    @staticmethod
    async def _token_request(client: httpx.AsyncClient, **fields: str) -> dict[str, Any]:
        response = await client.post(
            DEFAULT_GITHUB_ACCESS_TOKEN_URL,
            headers={"Accept": "application/json"},
            data={"client_id": client_id(), **fields},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("GitHub sent an unexpected answer")
        return payload

    @staticmethod
    async def _login_name(client: httpx.AsyncClient, access: str) -> str:
        # The code is spent by now, so a failure here must not lose the credential.
        try:
            login = await _fetch_github_account_id(
                client, user_url=DEFAULT_GITHUB_USER_URL, access_token=access
            )
        except (httpx.HTTPError, ValueError):
            return ""
        return login or ""

    @staticmethod
    def _from_payload(payload: dict[str, Any], login: str) -> _Stored:
        expires_in = payload.get("expires_in")
        return _Stored(
            login=login,
            access=str(payload["access_token"]),
            access_expires_at=time.time() + float(expires_in) if expires_in else None,
            refresh=str(payload.get("refresh_token") or ""),
        )


def get_feedback_account() -> FeedbackAccount:
    """The connection of whoever is asking; accounts never share one."""
    return FeedbackAccount(get_owner_secrets_root())
