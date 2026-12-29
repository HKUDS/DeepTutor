"""A GitHub that answers from a script, so no test reaches the network."""

from __future__ import annotations

from collections.abc import Callable
import json
from urllib.parse import parse_qsl

import httpx
import pytest

from deeptutor.services.feedback import account, report
from deeptutor.services.feedback.account import FeedbackAccount


class FakeGitHub:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict, str]] = []
        self.answers: dict[str, list[httpx.Response | Exception]] = {}
        self.before: Callable[[str], None] = lambda _path: None

    def answer(self, path: str, *responses: dict | tuple[int, dict] | Exception) -> None:
        self.answers[path] = [
            item
            if isinstance(item, Exception)
            else httpx.Response(item[0], json=item[1])
            if isinstance(item, tuple)
            else httpx.Response(200, json=item)
            for item in responses
        ]

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        text = request.content.decode()
        body = json.loads(text) if text.startswith("{") else dict(parse_qsl(text))
        self.calls.append((path, body, request.headers.get("Authorization", "")))
        self.before(path)
        answer = self.answers[path].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def client(self) -> httpx.AsyncClient:
        return account.GitHubClient(transport=httpx.MockTransport(self.handle))

    def sent(self, path: str) -> list[dict]:
        return [body for called, body, _auth in self.calls if called == path]


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def time(self) -> float:
        return self.now


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setenv("DEEPTUTOR_FEEDBACK_GITHUB_CLIENT_ID", "Iv1.test")
    monkeypatch.setattr(account, "github_client", fake.client)
    monkeypatch.setattr(account, "_CONNECT_RETRY_DELAYS", (0.0, 0.0))
    monkeypatch.setattr(report, "github_client", fake.client)
    return fake


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(account, "time", fake)
    return fake


@pytest.fixture
def owner(tmp_path, github: FakeGitHub, clock: Clock) -> FeedbackAccount:
    return FeedbackAccount(tmp_path / "user-secrets" / "alice")
