"""The OpenAI web search provider as the search service and Settings see it.

Acceptance from #4193: the answer and its citations come from one Responses
call, a rejected source takes the answer with it, and the provider is an
opt-in choice that leaves the others alone.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests

from deeptutor.services.config import SEARCH_PROVIDERS
from deeptutor.services.config.provider_runtime import ResolvedSearchConfig
from deeptutor.services.search import web_search
from deeptutor.services.search.consolidation import AnswerConsolidator
from deeptutor.services.search.providers import list_providers

QUERY = "How warm was Paris on Friday?"
PARIS = "https://a.example/friday"
OSLO = "https://b.example/oslo"
DEGREE = " \N{DEGREE SIGN}C"


class _Response:
    def __init__(self, payload: Any) -> None:
        self.payload = payload
        self.status_code = 200
        self.text = json.dumps(payload)

    def json(self) -> Any:
        return self.payload


def _reply(text: str, *annotations: dict[str, Any], searched: bool = True) -> dict[str, Any]:
    """One completed Responses reply whose message cites *annotations*."""
    return {
        "id": "resp_1",
        "model": "gpt-6-luna",
        "status": "completed",
        "output": [
            *(
                [{"type": "web_search_call", "id": "ws_1", "status": "completed"}]
                if searched
                else []
            ),
            {
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "output_text", "text": text, "annotations": list(annotations)}
                ],
            },
        ],
        "usage": {"input_tokens": 120, "output_tokens": 40, "total_tokens": 160},
    }


def _cited(text: str) -> str:
    return f"\ue200cite\ue201{text}\ue201"


_FRIDAY = {"type": "url_citation", "url": PARIS, "title": "Friday in Paris"}
_MONDAY = {"type": "url_citation", "url": OSLO, "title": "Oslo on Monday"}
ANSWER = _reply(
    "Paris saw 18"
    + DEGREE
    + _cited("turn0search0")
    + ". Oslo saw 5"
    + DEGREE
    + _cited("turn0search1")
    + ".",
    _FRIDAY,
    _MONDAY,
)


@pytest.fixture
def sent(monkeypatch) -> list[dict[str, Any]]:
    """Answer each request with the OpenAI reply; keep what the service sent."""
    calls: list[dict[str, Any]] = []

    def post(url: str, **kwargs: Any) -> _Response:
        calls.append({"url": url, **kwargs})
        return _Response(ANSWER)

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(
        requests, "get", lambda *args, **kwargs: pytest.fail("no keyed provider was reached")
    )
    return calls


def _pin(monkeypatch, *, api_key: str = "sk-test", filtering: dict | None = None) -> None:
    """Make OpenAI web search the active Search profile and keep the chain in the test."""
    monkeypatch.setattr(
        "deeptutor.services.search._get_web_search_config", lambda: {"enabled": True}
    )
    monkeypatch.setattr(
        "deeptutor.services.search.load_system_settings",
        lambda: {"web_search_source_filtering": filtering or {}},
    )
    monkeypatch.setattr(
        "deeptutor.services.search.resolve_search_runtime_config",
        lambda: ResolvedSearchConfig(
            provider="openai_responses",
            requested_provider="openai_responses",
            api_key=api_key,
            max_results=5,
        ),
    )
    monkeypatch.setattr("deeptutor.services.search.search_fallback_candidates", lambda _name: [])
    monkeypatch.setattr(
        "deeptutor.services.search.search_provider_credentials", lambda _name: ("", "")
    )


def _no_second_call(self: AnswerConsolidator, response: Any) -> Any:
    pytest.fail("the answer was rebuilt from the sources instead of kept")


def test_one_call_returns_the_answer_with_its_sources(sent, monkeypatch) -> None:
    _pin(monkeypatch)
    monkeypatch.setattr(AnswerConsolidator, "consolidate", _no_second_call)

    result = web_search(QUERY, provider="openai_responses")

    assert len(sent) == 1
    assert sent[0]["url"] == "https://api.openai.com/v1/responses"
    assert sent[0]["json"] == {
        "model": "gpt-6-luna",
        "input": QUERY,
        "tools": [{"type": "web_search"}],
    }
    assert sent[0]["headers"]["Authorization"] == "Bearer sk-test"
    assert result["provider"] == "openai_responses"
    assert result["model"] == "gpt-6-luna"
    assert result["answer"] == f"Paris saw 18{DEGREE}[1]. Oslo saw 5{DEGREE}[2]."
    assert [(c["reference"], c["url"], c["title"]) for c in result["citations"]] == [
        ("[1]", PARIS, "Friday in Paris"),
        ("[2]", OSLO, "Oslo on Monday"),
    ]
    assert result["usage"]["total_tokens"] == 160
    assert result["source_filter"]["answer_invalidated"] is False


def test_a_rejected_source_takes_the_answer_with_it(sent, monkeypatch) -> None:
    _pin(monkeypatch, filtering={"blocked_domains": ["a.example"]})

    result = web_search(QUERY, provider="openai_responses")

    # The prose leaned on the blocked page, so none of it is kept; what
    # remains is a plain list of the sources that passed the policy.
    assert "Paris saw 18" not in result["answer"]
    assert "Oslo saw 5" not in result["answer"]
    assert "**[1] Oslo on Monday**" in result["answer"]
    assert OSLO in result["answer"]
    assert PARIS not in json.dumps(result)
    assert [c["reference"] for c in result["citations"]] == ["[1]"]
    assert [row["url"] for row in result["search_results"]] == [OSLO]
    assert result["source_filter"]["answer_invalidated"] is True
    assert result["source_filter"]["removed_citations"] == 1
    assert result["source_filter"]["rejected_reasons"] == ["blocked_domain"]
    assert len(sent) == 1  # still the one call: nothing was asked of a model again


def test_settings_offer_it_as_a_keyed_provider() -> None:
    from deeptutor.api.routers.settings import _provider_choices

    spec = SEARCH_PROVIDERS["openai_responses"]
    assert (spec.requires_api_key, spec.soft_fallback, spec.supports_answer) == (True, False, True)
    assert "openai_responses" in list_providers()
    (option,) = [
        choice for choice in _provider_choices()["search"] if choice["value"] == "openai_responses"
    ]
    assert option["status"] == "supported"
    assert option["requires_api_key"] is True


def test_it_runs_only_with_its_own_key(sent, monkeypatch) -> None:
    _pin(monkeypatch, api_key="")
    with pytest.raises(ValueError, match="openai_responses requires api_key"):
        web_search(QUERY, provider="openai_responses")
    # Nothing was sent, and the billed choice never turned into DuckDuckGo.
    assert sent == []


def test_a_profile_still_on_another_provider_is_untouched(sent, monkeypatch) -> None:
    _pin(monkeypatch)
    monkeypatch.setattr(
        "deeptutor.services.search.resolve_search_runtime_config",
        lambda: ResolvedSearchConfig(
            provider="perplexity",
            requested_provider="perplexity",
            api_key="sk-test",
            max_results=3,
        ),
    )

    result = web_search(QUERY)

    assert result["provider"] == "perplexity"
    assert sent[0]["url"] == "https://api.perplexity.ai/v1/agent"
    assert sent[0]["json"] == {
        "effort": "fast",
        "input": QUERY,
        "tools": [{"type": "web_search", "max_results": 3}],
    }


def test_the_connection_check_passes_on_a_cited_answer(monkeypatch) -> None:
    from deeptutor.services.settings.provider_probe import test_search_access

    monkeypatch.setattr(requests, "post", lambda url, **kwargs: _Response(ANSWER))

    response = test_search_access("openai_responses", "", "sk-test")

    assert response.answer.startswith("Paris saw 18")
    assert [citation.url for citation in response.citations] == [PARIS, OSLO]


def test_the_connection_check_fails_when_nothing_was_searched(monkeypatch) -> None:
    from deeptutor.services.search.base import SearchProviderError
    from deeptutor.services.settings.provider_probe import test_search_access

    from_memory = _reply("The capital of France is Paris.", searched=False)
    monkeypatch.setattr(requests, "post", lambda url, **kwargs: _Response(from_memory))

    # A reply from the model's memory is not proof that the key can search.
    with pytest.raises(SearchProviderError, match="without searching"):
        test_search_access("openai_responses", "", "sk-test")
