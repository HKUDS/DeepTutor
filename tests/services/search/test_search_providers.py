"""Provider-level tests: the resolved search config must reach the HTTP call.

`web_search` hands every provider the same `max_results` / `proxy` knobs from the
active search profile. A provider that names its parameter differently silently
drops them, which is how Serper used to ignore both (it takes `num`, and never
passed `proxies`) and Jina used to return every result it got.
"""

from __future__ import annotations

import logging
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.services.search.providers.brave import BraveProvider
from deeptutor.services.search.providers.jina import JinaProvider
from deeptutor.services.search.providers.serper import SerperProvider
from deeptutor.services.search.providers.tavily import TavilyProvider

PROXY = "http://127.0.0.1:7890"


class _FakeResponse:
    status_code = 200
    text = ""

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def json(self) -> dict[str, Any]:
        return self._payload


@pytest.fixture
def calls(monkeypatch):
    """Capture requests made by any provider module."""
    captured: list[dict[str, Any]] = []
    payloads: dict[str, Any] = {
        "organic": [],
        "results": [],
        "web": {"results": []},
        "data": [],
    }

    def _record(method: str):
        def _call(url: str, **kwargs: Any) -> _FakeResponse:
            captured.append({"method": method, "url": url, **kwargs})
            return _FakeResponse(payloads)

        return _call

    for module in ("serper", "tavily", "brave", "jina"):
        target = f"deeptutor.services.search.providers.{module}.requests"

        class _FakeRequests:
            get = staticmethod(_record("GET"))
            post = staticmethod(_record("POST"))

        monkeypatch.setattr(target, _FakeRequests)
    return captured


def test_serper_maps_max_results_onto_num_and_honors_proxy(calls) -> None:
    provider = SerperProvider(api_key="k", proxy=PROXY)
    provider.search("q", max_results=3, proxy=PROXY)
    assert calls[-1]["json"]["num"] == 3
    assert calls[-1]["proxies"] == {"http": PROXY, "https": PROXY}


def test_serper_keeps_its_own_num_parameter(calls) -> None:
    provider = SerperProvider(api_key="k")
    provider.search("q", num=7)
    assert calls[-1]["json"]["num"] == 7
    assert "proxies" not in calls[-1]


def test_tavily_and_brave_already_carry_the_shared_knobs(calls) -> None:
    TavilyProvider(api_key="k", proxy=PROXY).search("q", max_results=3)
    assert calls[-1]["json"]["max_results"] == 3
    assert calls[-1]["proxies"] == {"http": PROXY, "https": PROXY}

    BraveProvider(api_key="k", proxy=PROXY).search("q", max_results=3)
    assert calls[-1]["params"]["count"] == 3
    assert calls[-1]["proxies"] == {"http": PROXY, "https": PROXY}


def test_jina_truncates_results_to_max_results(monkeypatch) -> None:
    rows = [
        {"title": f"t{i}", "url": f"https://e/{i}", "description": "d", "content": "c"}
        for i in range(6)
    ]

    class _FakeRequests:
        @staticmethod
        def get(url: str, **kwargs: Any) -> _FakeResponse:
            return _FakeResponse({"data": rows})

    monkeypatch.setattr("deeptutor.services.search.providers.jina.requests", _FakeRequests)

    capped = JinaProvider(api_key="k").search("q", max_results=2)
    assert len(capped.search_results) == 2
    assert len(capped.citations) == 2
    assert [c.id for c in capped.citations] == [1, 2]

    uncapped = JinaProvider(api_key="k").search("q")
    assert len(uncapped.search_results) == len(rows)


def test_provider_metadata_comes_from_the_spec_table() -> None:
    from deeptutor.services.config import SEARCH_PROVIDERS

    for cls in (SerperProvider, TavilyProvider, BraveProvider, JinaProvider):
        spec = SEARCH_PROVIDERS[cls.name]
        assert cls.display_name == spec.label
        assert cls.requires_api_key == spec.requires_api_key
        assert cls.supports_answer == spec.supports_answer


# --------------------------------------------------------------------------
# Providers added on top of the original seven. Each names its result cap
# something different, so the shared-knob contract is where they break first.
# --------------------------------------------------------------------------

# One body that every new provider can parse to an empty result set, so a
# single fake response serves them all.
_EMPTY_BODY: dict[str, Any] = {
    "code": 200,  # bocha treats a non-2xx `code` inside a 200 as an error
    "success": True,  # firecrawl
    "data": {"webPages": {"value": []}, "web": []},  # bocha / firecrawl
    "search_result": [],  # zhipu
    "references": [],  # qianfan
    "pageItems": [],  # aliyun_iqs
    "output": [],  # doubao
    "results": [],  # deepseek
    "result": {"links": []},  # olostep
}


def _limit_in_json(key: str):
    return lambda call: call["json"][key]


# (module, provider class, where the result cap lands in the request)
_NEW_PROVIDERS = [
    ("bocha", "BochaProvider", _limit_in_json("count")),
    ("zhipu", "ZhipuProvider", _limit_in_json("count")),
    ("firecrawl", "FirecrawlProvider", _limit_in_json("limit")),
    ("qianfan", "QianfanProvider", lambda c: c["json"]["resource_type_filter"][0]["top_k"]),
    ("doubao", "DoubaoProvider", lambda c: c["json"]["tools"][0]["limit"]),
    # aliyun_iqs has no count parameter at all — it caps client-side, which
    # `test_aliyun_iqs_caps_results_client_side` covers instead.
    ("aliyun_iqs", "AliyunIQSProvider", None),
    ("deepseek", "DeepSeekProvider", _limit_in_json("count")),
    # specstream also caps client-side (`test_specstream_caps_sources_client_side`).
    ("specstream", "SpecStreamProvider", None),
    ("olostep", "OlostepProvider", _limit_in_json("limit")),
]


def _provider_class(module: str, name: str):
    import importlib

    return getattr(importlib.import_module(f"deeptutor.services.search.providers.{module}"), name)


@pytest.fixture
def new_calls(monkeypatch):
    """Capture requests made by any of the newly added provider modules."""
    captured: list[dict[str, Any]] = []

    def _record(method: str):
        def _call(url: str, **kwargs: Any) -> _FakeResponse:
            captured.append({"method": method, "url": url, **kwargs})
            return _FakeResponse(_EMPTY_BODY)

        return _call

    for module, _, _ in _NEW_PROVIDERS:

        class _FakeRequests:
            get = staticmethod(_record("GET"))
            post = staticmethod(_record("POST"))

        monkeypatch.setattr(f"deeptutor.services.search.providers.{module}.requests", _FakeRequests)
    return captured


@pytest.mark.parametrize(("module", "cls_name", "read_limit"), _NEW_PROVIDERS)
def test_new_providers_carry_max_results_and_proxy(module, cls_name, read_limit, new_calls) -> None:
    provider = _provider_class(module, cls_name)(api_key="k", proxy=PROXY)
    provider.search("q", max_results=3)

    call = new_calls[-1]
    assert call["proxies"] == {"http": PROXY, "https": PROXY}
    if read_limit is not None:
        assert read_limit(call) == 3


@pytest.mark.parametrize(("module", "cls_name", "_read_limit"), _NEW_PROVIDERS)
def test_new_provider_metadata_comes_from_the_spec_table(module, cls_name, _read_limit) -> None:
    from deeptutor.services.config import SEARCH_PROVIDERS

    cls = _provider_class(module, cls_name)
    spec = SEARCH_PROVIDERS[cls.name]
    assert cls.display_name == spec.label
    assert cls.requires_api_key == spec.requires_api_key
    assert cls.supports_answer == spec.supports_answer
    # None of these can quietly become DuckDuckGo: the China-hosted ones would
    # fall back onto a network where it is unreachable.
    assert spec.soft_fallback is False


@pytest.mark.parametrize(("module", "cls_name", "_read_limit"), _NEW_PROVIDERS)
def test_new_providers_accept_a_base_url_override(module, cls_name, _read_limit, new_calls) -> None:
    """A self-hosted gateway has to be reachable without patching the class."""
    provider = _provider_class(module, cls_name)(api_key="k")
    provider.search("q", base_url="https://gateway.example/search")
    assert new_calls[-1]["url"] == "https://gateway.example/search"


def test_doubao_reads_answer_and_citations_off_annotations(monkeypatch) -> None:
    """Ark returns the answer inline; sources live in url_citation annotations."""
    body = {
        "model": "doubao-seed-1-6-251015",
        "status": "completed",
        "output": [
            {"type": "web_search_call", "id": "ws_1", "status": "completed"},
            {
                "type": "message",
                "role": "assistant",
                "content": [
                    {
                        "type": "output_text",
                        "text": "答案。",
                        "annotations": [
                            {
                                "type": "url_citation",
                                "title": "T1",
                                "url": "https://e/1",
                                "site_name": "站点",
                                "publish_time": "2026-08-01",
                                "summary": "s1",
                            },
                            # Same source cited twice — must collapse to one.
                            {"type": "url_citation", "title": "T1", "url": "https://e/1"},
                            {"type": "url_citation", "title": "T2", "url": "https://e/2"},
                        ],
                    }
                ],
            },
        ],
        "usage": {"input_tokens": 11, "output_tokens": 22, "total_tokens": 33},
    }

    class _FakeRequests:
        @staticmethod
        def post(url: str, **kwargs: Any) -> _FakeResponse:
            return _FakeResponse(body)

    monkeypatch.setattr("deeptutor.services.search.providers.doubao.requests", _FakeRequests)

    from deeptutor.services.search.providers.doubao import DoubaoProvider

    result = DoubaoProvider(api_key="k").search("q")
    assert result.answer == "答案。"
    assert [c.url for c in result.citations] == ["https://e/1", "https://e/2"]
    assert [c.id for c in result.citations] == [1, 2]
    assert result.citations[0].website == "站点"
    assert result.citations[0].date == "2026-08-01"
    assert result.usage["total_tokens"] == 33


def test_doubao_rejects_an_unknown_source() -> None:
    from deeptutor.services.search.providers.doubao import DoubaoProvider

    with pytest.raises(ValueError, match="Doubao source"):
        DoubaoProvider(api_key="k").search("q", sources=["weibo"])


def test_qianfan_maps_its_native_citation_fields(monkeypatch) -> None:
    """Citation's web_anchor/icon/website fields came from this API's shape."""
    body = {
        "request_id": "r1",
        "references": [
            {
                "id": 1,
                "title": "T",
                "url": "https://e/1",
                "snippet": "s",
                "content": "c",
                "type": "web",
                "date": "2026-08-01",
                "web_anchor": "anchor",
                "icon": "https://e/i.png",
                "website": "站点",
            }
        ],
    }

    class _FakeRequests:
        @staticmethod
        def post(url: str, **kwargs: Any) -> _FakeResponse:
            return _FakeResponse(body)

    monkeypatch.setattr("deeptutor.services.search.providers.qianfan.requests", _FakeRequests)

    from deeptutor.services.search.providers.qianfan import QianfanProvider

    citation = QianfanProvider(api_key="k").search("q").citations[0]
    assert citation.web_anchor == "anchor"
    assert citation.website == "站点"
    assert citation.icon == "https://e/i.png"
    assert citation.type == "web"


def test_aliyun_iqs_caps_results_client_side(monkeypatch) -> None:
    """IQS always returns a page of 10; the cap has to be applied on our side."""
    body = {
        "requestId": "r1",
        "pageItems": [
            {
                "title": f"t{i}",
                "link": f"https://e/{i}",
                "snippet": "s",
                "mainText": "m",
                # Milliseconds since epoch, not a date string.
                "publishTime": 1754006400000,
                "score": 0.5,
            }
            for i in range(10)
        ],
        "searchInformation": {"total": 100},
    }

    class _FakeRequests:
        @staticmethod
        def get(url: str, **kwargs: Any) -> _FakeResponse:
            return _FakeResponse(body)

    monkeypatch.setattr("deeptutor.services.search.providers.aliyun_iqs.requests", _FakeRequests)

    from deeptutor.services.search.providers.aliyun_iqs import AliyunIQSProvider

    result = AliyunIQSProvider(api_key="k").search("q", max_results=3)
    assert len(result.search_results) == 3
    assert len(result.citations) == 3
    # The epoch stamp must not reach the model as a raw integer.
    assert result.citations[0].date.count("-") == 2


_SPECSTREAM_FACT_BODY: dict[str, Any] = {
    "data": {
        "kind": "fact",
        "query": "Who is the CEO of Stripe",
        "answer": {
            "value": "Patrick Collison",
            "page": "https://en.wikipedia.org/wiki/Patrick_Collison",
            "seen_at": "2026-11-05T01:06:52+00:00",
        },
        "rows": [
            {
                "name": "Patrick Collison",
                "page": "https://en.wikipedia.org/wiki/Patrick_Collison",
                "probability": 0.64,
            },
            {"name": "John Collison", "page": "https://e/john", "probability": 0.2},
        ],
        "sources": [
            {
                "url": "https://en.wikipedia.org/wiki/Patrick_Collison",
                "title": "Patrick Collison - Wikipedia",
                "site": "en.wikipedia.org",
                "snippet": "Irish businessman",
                "published": "2026-01-02T03:04:05+00:00",
                "cited": True,
            },
            {
                "url": "https://www.forbes.com/profile/patrick-collison/",
                "title": "Patrick Collison - Forbes",
                "site": "forbes.com",
                "snippet": "Stripe cofounder",
                "cited": False,
            },
        ],
        "id": "a1",
        "request_id": "req-1",
        "took_ms": 2404,
        "price_usd": 0.005,
    }
}


class _SpecStreamCapture:
    """Fake requests.get that records the call and replies with a set body."""

    def __init__(self, body: dict[str, Any]) -> None:
        self.calls: list[dict[str, Any]] = []
        self._body = body

    def get(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.calls.append({"method": "GET", "url": url, **kwargs})
        return _FakeResponse(self._body)


def test_specstream_sends_bearer_key_and_plain_query(monkeypatch) -> None:
    capture = _SpecStreamCapture(_SPECSTREAM_FACT_BODY)
    monkeypatch.setattr("deeptutor.services.search.providers.specstream.requests", capture)

    from deeptutor.services.search.providers.specstream import SpecStreamProvider

    SpecStreamProvider(api_key="k").search("Who is the CEO of Stripe?")

    call = capture.calls[-1]
    assert call["method"] == "GET"
    assert call["url"] == "https://api.specstream.ai/v1/web-search"
    assert call["headers"]["Authorization"] == "Bearer k"
    assert call["params"] == {"q": "Who is the CEO of Stripe?"}


def test_specstream_caps_sources_client_side(monkeypatch) -> None:
    """web-search has no count parameter; every source read comes back."""
    body = {
        "data": {
            "kind": "fact",
            "answer": None,
            "rows": [],
            "sources": [
                {"url": f"https://e/{i}", "title": f"t{i}", "site": "e", "snippet": "s"}
                for i in range(6)
            ],
        }
    }
    capture = _SpecStreamCapture(body)
    monkeypatch.setattr("deeptutor.services.search.providers.specstream.requests", capture)

    from deeptutor.services.search.providers.specstream import SpecStreamProvider

    result = SpecStreamProvider(api_key="k").search("q", max_results=2)
    assert len(result.search_results) == 2
    assert len(result.citations) == 2
    assert [c.id for c in result.citations] == [1, 2]


def test_specstream_maps_answer_sources_and_rows(monkeypatch) -> None:
    capture = _SpecStreamCapture(_SPECSTREAM_FACT_BODY)
    monkeypatch.setattr("deeptutor.services.search.providers.specstream.requests", capture)

    from deeptutor.services.search.providers.specstream import SpecStreamProvider

    result = SpecStreamProvider(api_key="k").search("Who is the CEO of Stripe?")
    # The confirmed answer is the provider's own; consolidation must not rewrite it.
    assert result.answer == "Patrick Collison"
    assert result.provider == "specstream"
    top = result.citations[0]
    assert top.url == "https://en.wikipedia.org/wiki/Patrick_Collison"
    assert top.title == "Patrick Collison - Wikipedia"
    assert top.snippet == "Irish businessman"
    assert top.source == "en.wikipedia.org"
    assert top.website == "en.wikipedia.org"
    assert top.date == "2026-01-02T03:04:05+00:00"
    assert result.metadata["kind"] == "fact"
    assert result.metadata["request_id"] == "req-1"
    assert result.metadata["took_ms"] == 2404
    # List rows survive in metadata: on a list request they are the results.
    assert result.metadata["rows"][0] == {
        "name": "Patrick Collison",
        "page": "https://en.wikipedia.org/wiki/Patrick_Collison",
        "probability": 0.64,
    }


def test_specstream_surfaces_http_errors(monkeypatch) -> None:
    class _ErrorResponse:
        status_code = 402
        text = "insufficient_balance"

    class _FakeRequests:
        @staticmethod
        def get(url: str, **kwargs: Any) -> _ErrorResponse:
            return _ErrorResponse()

    monkeypatch.setattr("deeptutor.services.search.providers.specstream.requests", _FakeRequests)

    from deeptutor.services.search.providers.specstream import SpecStreamProvider

    with pytest.raises(Exception, match="402"):
        SpecStreamProvider(api_key="k").search("q")


def test_specstream_is_registered() -> None:
    from deeptutor.services.search.providers import list_providers

    assert "specstream" in list_providers()


def test_bocha_surfaces_an_error_carried_inside_a_200(monkeypatch) -> None:
    class _FakeRequests:
        @staticmethod
        def post(url: str, **kwargs: Any) -> _FakeResponse:
            return _FakeResponse({"code": 403, "msg": "quota exhausted"})

    monkeypatch.setattr("deeptutor.services.search.providers.bocha.requests", _FakeRequests)

    from deeptutor.services.search.providers.bocha import BochaProvider

    with pytest.raises(Exception, match="quota exhausted"):
        BochaProvider(api_key="k").search("q")


# --------------------------------------------------------------------------
# Serply: one key, three Google verticals (web / news / scholar). It is a GET
# API, so the cap lands in `params`, and the news feed ignores `num` server-side.
# --------------------------------------------------------------------------

_SERPLY_BODIES: dict[str, dict[str, Any]] = {
    "search": {
        "results": [
            {
                "title": "Attention Is All You Need - arXiv",
                "link": "https://arxiv.org/abs/1706.03762",
                "description": "The dominant sequence transduction models...",
                "metadata": {"display_url": "arxiv.org"},
            }
        ],
        "related_searches": [{"query": "transformer paper"}],
    },
    "news": {
        "feed": {
            "entries": [
                {
                    "title": f"Story {i}",
                    "link": f"https://news.google.com/articles/{i}",
                    "summary": "<a href='x'>Genuine</a> attention &amp; chatbots",
                    "published": "Mon, 25 Aug 2026 09:00:00 GMT",
                    "source": "Example Times",
                }
                for i in range(10)
            ]
        }
    },
    "scholar": {
        "articles": [
            {
                "id": "W2626778328",
                "title": "Attention Is All You Need",
                "link": "https://doi.org/10.65215/2q58a426",
                "description": "We propose a new simple network architecture...",
                "author": {"names": "A Vaswani, N Shazeer - 2017"},
                "extras": {"citations": {"count": 120000}},
                "doc": {"link": "https://example.org/attention.pdf", "type": "PDF"},
            }
        ]
    },
}


@pytest.fixture
def serply_calls(monkeypatch):
    """Capture Serply GETs and answer each with the fixture body for its mode."""
    captured: list[dict[str, Any]] = []

    def _get(url: str, **kwargs: Any) -> _FakeResponse:
        captured.append({"method": "GET", "url": url, **kwargs})
        mode = url.rsplit("/", 2)[-2]
        return _FakeResponse(_SERPLY_BODIES[mode])

    class _FakeRequests:
        get = staticmethod(_get)

    monkeypatch.setattr("deeptutor.services.search.providers.serply.requests", _FakeRequests)
    return captured


def test_serply_carries_max_results_proxy_and_base_url_root(serply_calls) -> None:
    from deeptutor.services.search.providers.serply import SerplyProvider

    provider = SerplyProvider(api_key="k", proxy=PROXY)
    provider.search("attention & focus", max_results=3, base_url="https://gateway.example/v1/")

    call = serply_calls[-1]
    assert call["url"] == ("https://gateway.example/v1/search/q=attention+%26+focus&num=3")
    assert "params" not in call
    assert call["headers"]["X-Api-Key"] == "k"
    assert call["proxies"] == {"http": PROXY, "https": PROXY}


def test_serply_metadata_comes_from_the_spec_table() -> None:
    from deeptutor.services.config import SEARCH_PROVIDERS
    from deeptutor.services.search.providers import list_providers
    from deeptutor.services.search.providers.serply import SerplyProvider

    spec = SEARCH_PROVIDERS["serply"]
    assert "serply" in list_providers()
    assert SerplyProvider.display_name == spec.label
    assert SerplyProvider.requires_api_key is True
    assert SerplyProvider.supports_answer is False
    # Paid provider: never quietly turn a billed key into DuckDuckGo.
    assert spec.soft_fallback is False


def test_serply_web_rows_map_onto_search_results(serply_calls) -> None:
    from deeptutor.services.search.providers.serply import SerplyProvider

    response = SerplyProvider(api_key="k").search("attention is all you need")

    assert response.provider == "serply"
    assert response.answer == ""
    (row,) = response.search_results
    assert row.url == "https://arxiv.org/abs/1706.03762"
    assert row.source == "arxiv.org"
    assert response.citations[0].reference == "[1]"
    assert response.metadata["relatedSearches"] == [{"query": "transformer paper"}]


def test_serply_news_trims_client_side_and_strips_html(serply_calls) -> None:
    from deeptutor.services.search.providers.serply import SerplyProvider

    response = SerplyProvider(api_key="k").search("chatbots", mode="news", max_results=4)

    assert "/news/q=chatbots&num=4" in serply_calls[-1]["url"]
    assert len(response.search_results) == 4
    assert response.search_results[0].snippet == "Genuine attention & chatbots"
    assert response.search_results[0].source == "Example Times"
    assert response.search_results[0].date.startswith("Mon, 25 Aug 2026")


def test_serply_scholar_rows_render_through_the_academic_template(serply_calls) -> None:
    from deeptutor.services.search.consolidation import AnswerConsolidator
    from deeptutor.services.search.providers.serply import SerplyProvider

    response = SerplyProvider(api_key="k").search("attention", mode="scholar")

    assert response.provider == "serply_scholar"
    (row,) = response.search_results
    assert row.attributes == {
        "publicationInfo": "A Vaswani, N Shazeer - 2017",
        "citedBy": 120000,
        "pdfUrl": "https://example.org/attention.pdf",
        "paperId": "W2626778328",
    }
    rendered = AnswerConsolidator().consolidate(response).answer
    assert "Cited by: 120000" in rendered
    assert "[PDF](https://example.org/attention.pdf)" in rendered


def test_serply_rejects_an_unknown_mode() -> None:
    from deeptutor.services.search.providers.serply import SerplyProvider

    with pytest.raises(ValueError, match="mode"):
        SerplyProvider(api_key="k").search("q", mode="images")


# --------------------------------------------------------------------------
# SearchApi: one key, three Google engines (google / google_news /
# google_scholar) behind a single GET endpoint selected by `engine`. Google no
# longer honors `num` for web and news, so those rows are cut client-side.
# --------------------------------------------------------------------------

_SEARCHAPI_BODIES: dict[str, dict[str, Any]] = {
    "google": {
        "organic_results": [
            {
                "position": i + 1,
                "title": f"Result {i}" if i else "[1706.03762] Attention Is All You Need",
                "link": f"https://example.org/{i}" if i else "https://arxiv.org/abs/1706.03762",
                "source": "arXiv",
                "domain": "arxiv.org",
                "snippet": "We propose a new simple network architecture, the Transformer...",
                "date": "Jun 12, 2017",
            }
            for i in range(10)
        ],
        "related_searches": [{"query": "transformer paper"}],
        "knowledge_graph": {"title": "Attention Is All You Need"},
    },
    "google_news": {
        "organic_results": [
            {
                "position": i + 1,
                "title": f"Story {i}",
                "link": f"https://news.google.com/articles/{i}",
                "source": "Example Times",
                "date": "8 hours ago",
                "iso_date": "2026-11-10T11:00:00Z",
                "snippet": "Genuine attention & chatbots",
            }
            for i in range(10)
        ]
    },
    "google_scholar": {
        "organic_results": [
            {
                "position": 1,
                "title": "Attention is all you need",
                "data_cid": "5Gohgn6QFikJ",
                "link": "https://proceedings.neurips.cc/paper/7181-attention-is-all-you-need",
                "publication": "A Vaswani, N Shazeer, N Parmar - Advances in neural ..., 2017",
                "snippet": "The dominant sequence transduction models...",
                "inline_links": {
                    "cited_by": {"total": 281445, "link": "https://scholar.google.com/x"}
                },
                "resource": {"name": "[PDF]", "link": "https://example.org/attention.pdf"},
                "authors": [{"name": "A Vaswani"}, {"name": "N Shazeer"}],
            },
            {
                "position": 2,
                "title": "Is Attention All You Need?",
                "data_cid": "QEhbjTxy5DIJ",
                "link": "https://link.springer.com/chapter/10.1007/978-3-031-84300-6_13",
                "snippet": "We show how transformers...",
                "inline_links": {"cited_by": {"total": 14}},
                # Scholar renders a dead "[PDF]" badge as a javascript: href.
                "resource": {
                    "name": "[PDF]",
                    "link": "https://scholar.google.comjavascript:void(0)",
                },
                "authors": [{"name": "P Mineault"}],
            },
        ]
    },
}


@pytest.fixture
def searchapi_calls(monkeypatch):
    """Capture SearchApi GETs and answer each with the fixture body for its engine."""
    captured: list[dict[str, Any]] = []

    def _get(url: str, **kwargs: Any) -> _FakeResponse:
        captured.append({"method": "GET", "url": url, **kwargs})
        return _FakeResponse(_SEARCHAPI_BODIES[kwargs["params"]["engine"]])

    class _FakeRequests:
        get = staticmethod(_get)

    monkeypatch.setattr("deeptutor.services.search.providers.searchapi.requests", _FakeRequests)
    return captured


def test_searchapi_sends_bearer_header_params_proxy_and_base_url_root(searchapi_calls) -> None:
    from deeptutor.services.search.providers.searchapi import SearchApiProvider

    provider = SearchApiProvider(api_key="k", proxy=PROXY)
    provider.search("attention & focus", max_results=3, base_url="https://gateway.example/v1/")

    call = searchapi_calls[-1]
    assert call["url"] == "https://gateway.example/v1/search"
    assert call["params"] == {"engine": "google", "q": "attention & focus"}
    assert "num" not in call["params"]
    assert "api_key" not in call["params"] and "k" not in call["url"]
    assert call["headers"]["Authorization"] == "Bearer k"
    assert call["headers"]["User-Agent"] == "DeepTutor"
    assert call["proxies"] == {"http": PROXY, "https": PROXY}


def test_searchapi_forwards_gl_and_hl_only_when_given(searchapi_calls) -> None:
    from deeptutor.services.search.providers.searchapi import SearchApiProvider

    SearchApiProvider(api_key="k").search("q", gl="br", hl="pt")
    assert searchapi_calls[-1]["params"]["gl"] == "br"
    assert searchapi_calls[-1]["params"]["hl"] == "pt"
    assert "proxies" not in searchapi_calls[-1]


def test_searchapi_metadata_comes_from_the_spec_table() -> None:
    from deeptutor.services.config import SEARCH_PROVIDERS
    from deeptutor.services.search.providers import list_providers
    from deeptutor.services.search.providers.searchapi import SearchApiProvider

    spec = SEARCH_PROVIDERS["searchapi"]
    assert "searchapi" in list_providers()
    assert SearchApiProvider.display_name == spec.label == "SearchApi"
    assert SearchApiProvider.requires_api_key is True
    assert SearchApiProvider.supports_answer is False
    # Paid provider: never quietly turn a billed key into DuckDuckGo.
    assert spec.soft_fallback is False


def test_searchapi_web_rows_map_and_are_cut_to_max_results(searchapi_calls) -> None:
    from deeptutor.services.search.providers.searchapi import SearchApiProvider

    response = SearchApiProvider(api_key="k").search("attention is all you need", max_results=3)

    assert response.provider == "searchapi"
    assert response.model == "searchapi-google"
    assert response.answer == ""
    assert len(response.search_results) == len(response.citations) == 3
    row = response.search_results[0]
    assert row.url == "https://arxiv.org/abs/1706.03762"
    assert row.source == "arXiv"
    assert row.date == "Jun 12, 2017"
    assert response.citations[0].reference == "[1]"
    assert response.metadata["relatedSearches"] == [{"query": "transformer paper"}]
    assert response.metadata["knowledgeGraph"] == {"title": "Attention Is All You Need"}


def test_searchapi_news_preserves_links_and_trims_client_side(searchapi_calls) -> None:
    from deeptutor.services.search.providers.searchapi import SearchApiProvider

    response = SearchApiProvider(api_key="k").search("chatbots", mode="news", max_results=4)

    params = searchapi_calls[-1]["params"]
    assert params["engine"] == "google_news"
    assert "link" not in params
    assert response.search_results[0].url == "https://news.google.com/articles/0"
    assert "num" not in params
    assert len(response.search_results) == 4
    assert response.search_results[0].snippet == "Genuine attention & chatbots"
    assert response.search_results[0].source == "Example Times"
    assert response.search_results[0].date == "2026-11-10T11:00:00Z"


def test_searchapi_scholar_rows_render_through_the_academic_template(searchapi_calls) -> None:
    from deeptutor.services.search.consolidation import AnswerConsolidator
    from deeptutor.services.search.providers.searchapi import SearchApiProvider

    response = SearchApiProvider(api_key="k").search("attention", mode="scholar", max_results=50)

    params = searchapi_calls[-1]["params"]
    assert params["engine"] == "google_scholar"
    assert params["num"] == 20  # Scholar still honors num, capped at its 20
    assert response.provider == "searchapi_scholar"
    first, second = response.search_results
    assert first.attributes == {
        "publicationInfo": "A Vaswani, N Shazeer, N Parmar - Advances in neural ..., 2017",
        "citedBy": 281445,
        "pdfUrl": "https://example.org/attention.pdf",
        "paperId": "5Gohgn6QFikJ",
    }
    # No publication string: fall back to the author names; dead PDF badge dropped.
    assert second.attributes == {
        "publicationInfo": "P Mineault",
        "citedBy": 14,
        "paperId": "QEhbjTxy5DIJ",
    }
    rendered = AnswerConsolidator().consolidate(response).answer
    assert "Cited by: 281445" in rendered
    assert "[PDF](https://example.org/attention.pdf)" in rendered
    assert "javascript:" not in rendered


def test_searchapi_surfaces_the_api_error_message(monkeypatch) -> None:
    from deeptutor.services.search.providers.searchapi import SearchApiProvider

    class _Unauthorized(_FakeResponse):
        status_code = 401
        text = '{"error":"Invalid API key."}'

    class _FakeRequests:
        get = staticmethod(lambda url, **kwargs: _Unauthorized({"error": "Invalid API key."}))

    monkeypatch.setattr("deeptutor.services.search.providers.searchapi.requests", _FakeRequests)
    with pytest.raises(Exception, match="401 - Invalid API key."):
        SearchApiProvider(api_key="bad").search("q")


def test_searchapi_rejects_a_non_json_body(monkeypatch) -> None:
    from deeptutor.services.search.providers.searchapi import SearchApiProvider

    class _Garbled(_FakeResponse):
        text = "<html>upstream timeout</html>"

        def json(self) -> dict[str, Any]:
            raise ValueError("No JSON object could be decoded")

    class _FakeRequests:
        get = staticmethod(lambda url, **kwargs: _Garbled({}))

    monkeypatch.setattr("deeptutor.services.search.providers.searchapi.requests", _FakeRequests)
    with pytest.raises(Exception, match="not valid JSON"):
        SearchApiProvider(api_key="k").search("q")


def test_searchapi_rejects_an_unknown_mode() -> None:
    from deeptutor.services.search.providers.searchapi import SearchApiProvider

    with pytest.raises(ValueError, match="mode"):
        SearchApiProvider(api_key="k").search("q", mode="images")


# --------------------------------------------------------------------------
# You.com: authenticated Search API.
# --------------------------------------------------------------------------

_YOUCOM_BODY: dict[str, Any] = {
    "results": {
        "web": [
            {
                "url": "https://example.com/guide",
                "title": "Example Guide",
                "description": "Fallback description",
                "snippets": ["First passage.", "Second passage."],
                "page_age": "2026-10-01T12:00:00Z",
            },
            {
                "url": "https://example.org/second",
                "title": "Second Guide",
                "description": "Description only",
            },
        ]
    },
    "metadata": {"search_uuid": "uuid-123", "latency": 0.42},
}


@pytest.fixture
def youcom_calls(monkeypatch):
    captured: list[dict[str, Any]] = []

    def _get(url: str, **kwargs: Any) -> _FakeResponse:
        captured.append({"method": "GET", "url": url, **kwargs})
        return _FakeResponse(_YOUCOM_BODY)

    class _FakeRequests:
        get = staticmethod(_get)

    monkeypatch.setattr("deeptutor.services.search.providers.youcom.requests", _FakeRequests)
    return captured


def test_youcom_rejects_missing_key_before_network(youcom_calls, monkeypatch) -> None:
    from deeptutor.services.search.providers.youcom import YouComProvider

    monkeypatch.setattr(YouComProvider, "_get_api_key", lambda self: "")
    with pytest.raises(ValueError, match="requires an API key"):
        YouComProvider(proxy=PROXY).search("attention")
    assert youcom_calls == []


def test_youcom_keyed_request_uses_search_api_endpoint_and_header(youcom_calls) -> None:
    from deeptutor.services.search.providers.youcom import YouComProvider

    YouComProvider(api_key="k").search("attention", max_results=3)

    call = youcom_calls[-1]
    assert call["url"] == "https://ydc-index.io/v1/search"
    assert call["params"]["count"] == 3
    assert call["headers"]["X-API-Key"] == "k"


def test_youcom_maps_rows_snippets_and_metadata(youcom_calls) -> None:
    from deeptutor.services.search.providers.youcom import YouComProvider

    response = YouComProvider(api_key="k").search("attention", max_results=1)

    assert response.provider == "you"
    assert response.answer == ""
    assert response.model == "you-web-search"
    (row,) = response.search_results
    assert row.title == "Example Guide"
    assert row.url == "https://example.com/guide"
    assert row.snippet == "First passage.\nSecond passage."
    assert row.source == "example.com"
    assert row.date == "2026-10-01T12:00:00Z"
    assert response.citations[0].reference == "[1]"
    assert response.metadata == {
        "finish_reason": "stop",
        "search_uuid": "uuid-123",
        "latency": 0.42,
    }


def test_youcom_maps_description_when_snippets_are_absent(youcom_calls) -> None:
    from deeptutor.services.search.providers.youcom import YouComProvider

    response = YouComProvider(api_key="k").search("attention", max_results=2)

    assert response.search_results[1].snippet == "Description only"
    assert response.search_results[1].source == "example.org"


def test_youcom_metadata_comes_from_the_spec_table() -> None:
    from deeptutor.services.config import SEARCH_PROVIDERS
    from deeptutor.services.search.providers import list_providers
    from deeptutor.services.search.providers.youcom import YouComProvider

    spec = SEARCH_PROVIDERS["you"]
    assert "you" in list_providers()
    assert YouComProvider.display_name == spec.label
    assert YouComProvider.requires_api_key is True
    assert YouComProvider.supports_answer is False
    assert spec.soft_fallback is True


def test_youcom_surfaces_http_errors(monkeypatch) -> None:
    class _ErrorResponse:
        status_code = 429
        text = "rate limit exceeded"

        def json(self) -> dict[str, Any]:
            return {}

    class _FakeRequests:
        @staticmethod
        def get(url: str, **kwargs: Any) -> _ErrorResponse:
            return _ErrorResponse()

    monkeypatch.setattr("deeptutor.services.search.providers.youcom.requests", _FakeRequests)

    from deeptutor.services.search.providers.youcom import YouComProvider

    with pytest.raises(Exception, match="429 - rate limit exceeded"):
        YouComProvider(api_key="k").search("q")


# --------------------------------------------------------------------------
# WebRouter: keyless, routes one search across its backends with fallback.
# The library is faked at the module boundary, like `requests` above; one
# contract test runs the real library over an httpx mock transport.
# --------------------------------------------------------------------------


def _wr_row(**fields: Any) -> SimpleNamespace:
    row = {"url": "", "title": "", "description": "", "content": "", "published_date": None}
    return SimpleNamespace(**{**row, **fields})


_WEBROUTER_ROWS = [
    _wr_row(
        title="Example Guide",
        url="https://example.com/guide",
        description="Guide snippet.",
        content="Full page body.",
        published_date="2026-10-01",
    ),
    _wr_row(title="Body only", url="https://example.org/body", content="Body text."),
    _wr_row(title="Third", url="https://example.net/third", description="Third snippet."),
]


@pytest.fixture
def webrouter_calls(monkeypatch):
    """Install a fake ``web_router`` module and record every router it builds."""
    captured: list[dict[str, Any]] = []

    class _FakeRouter:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.call: dict[str, Any] = {"init": (args, kwargs), "closed": False}
            captured.append(self.call)

        def __enter__(self) -> _FakeRouter:
            return self

        def __exit__(self, *exc: Any) -> None:
            self.call["closed"] = True

        def search(self, query: str, **kwargs: Any) -> SimpleNamespace:
            self.call.update(query=query, **kwargs)
            return SimpleNamespace(
                provider="tavily", request_id="req-1", results=list(_WEBROUTER_ROWS)
            )

    monkeypatch.setitem(sys.modules, "web_router", SimpleNamespace(WebRouter=_FakeRouter))
    return captured


def test_webrouter_sends_capped_count_timeout_and_skips_data_apis(webrouter_calls) -> None:
    from deeptutor.services.search.providers.webrouter import WebRouterProvider

    WebRouterProvider().search("attention", max_results=50, timeout=12)

    (call,) = webrouter_calls
    assert call["init"] == (
        (),
        {"provider": "auto", "provider_config": {}, "use_environment": False},
    )
    assert call["query"] == "attention"
    assert call["max_results"] == 20
    assert call["timeout"] == 12.0
    assert call["data_apis"] is False
    assert call["closed"] is True


def test_webrouter_maps_rows_and_names_the_serving_backend(webrouter_calls) -> None:
    from deeptutor.services.search.providers.webrouter import WebRouterProvider

    response = WebRouterProvider().search("attention", max_results=2)

    assert response.provider == "webrouter"
    assert response.answer == ""
    assert response.model == "webrouter:tavily"
    assert response.metadata == {
        "finish_reason": "stop",
        "backend": "tavily",
        "request_id": "req-1",
    }
    first, second = response.search_results
    assert first.title == "Example Guide"
    assert first.url == "https://example.com/guide"
    assert first.snippet == "Guide snippet."
    assert first.date == "2026-10-01"
    assert first.source == "example.com"
    # No backend snippet: fall back to the page body.
    assert second.snippet == "Body text."
    assert second.date == ""
    assert [c.reference for c in response.citations] == ["[1]", "[2]"]
    assert response.citations[0].url == "https://example.com/guide"


def test_webrouter_closes_the_router_when_the_search_fails(monkeypatch, webrouter_calls) -> None:
    from deeptutor.services.search.providers.webrouter import WebRouterProvider

    router_cls = sys.modules["web_router"].WebRouter

    def _fail(self, query: str, **kwargs: Any) -> None:
        raise RuntimeError("every backend failed")

    monkeypatch.setattr(router_cls, "search", _fail)
    with pytest.raises(RuntimeError, match="every backend failed"):
        WebRouterProvider().search("attention")
    assert webrouter_calls[-1]["closed"] is True


def test_webrouter_explains_a_missing_package(monkeypatch) -> None:
    from deeptutor.services.search.providers.webrouter import WebRouterProvider

    monkeypatch.setitem(sys.modules, "web_router", None)
    with pytest.raises(ImportError, match="pip install webrouter"):
        WebRouterProvider().search("attention")


def test_webrouter_metadata_comes_from_the_spec_table() -> None:
    from deeptutor.services.config import SEARCH_PROVIDERS
    from deeptutor.services.search.providers import get_available_providers, list_providers
    from deeptutor.services.search.providers.webrouter import WebRouterProvider

    spec = SEARCH_PROVIDERS["webrouter"]
    assert "webrouter" in list_providers()
    assert "webrouter" in get_available_providers()
    assert WebRouterProvider.display_name == spec.label == "WebRouter (no proxy support)"
    assert WebRouterProvider.requires_api_key is False
    assert WebRouterProvider.supports_answer is False
    assert spec.soft_fallback is True


def test_webrouter_maps_a_real_library_response(monkeypatch) -> None:
    """Contract check against the installed library: Brave pinned, HTTP mocked."""
    httpx = pytest.importorskip("httpx")
    web_router = pytest.importorskip("web_router")
    from deeptutor.services.search.providers.webrouter import WebRouterProvider

    sent: list[Any] = []

    def _brave(request: Any) -> Any:
        sent.append(request)
        body = {
            "web": {
                "results": [
                    {
                        "title": "Attention Is All You Need",
                        "url": "https://arxiv.org/abs/1706.03762",
                        "description": "The Transformer paper.",
                    }
                ]
            }
        }
        return httpx.Response(200, json=body)

    real_router = web_router.WebRouter
    transport = httpx.MockTransport(_brave)
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "ambient-key-must-not-be-used")
    monkeypatch.setattr(
        web_router,
        "WebRouter",
        lambda **kwargs: real_router(
            **{
                **kwargs,
                "provider_config": {
                    "brave": {**kwargs["provider_config"]["brave"], "transport": transport}
                },
            }
        ),
    )

    response = WebRouterProvider(backend="brave", api_key="test-key").search(
        "attention", max_results=3
    )

    assert sent and sent[0].url.host == "api.search.brave.com"
    assert sent[0].headers["X-Subscription-Token"] == "test-key"
    assert sent[0].url.params["q"] == "attention"
    assert response.model == "webrouter:brave"
    (row,) = response.search_results
    assert row.title == "Attention Is All You Need"
    assert row.url == "https://arxiv.org/abs/1706.03762"
    assert row.snippet == "The Transformer paper."
    assert row.source == "arxiv.org"


def test_webrouter_real_auto_members_ignore_environment_keys(monkeypatch, tmp_path) -> None:
    web_router = pytest.importorskip("web_router")
    from deeptutor.services.search.providers.webrouter import WebRouterProvider

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "synthetic-ambient-brave")
    monkeypatch.setenv("EXA_API_KEY", "synthetic-ambient-exa")
    real_router = web_router.WebRouter

    class CheckedMembers(Exception):
        pass

    def inspect_router(**kwargs):
        with real_router(**kwargs) as router:
            members = router.get_provider().members
            assert "brave" not in members
            assert "exa" not in members
            assert members
        raise CheckedMembers

    monkeypatch.setattr(web_router, "WebRouter", inspect_router)
    with pytest.raises(CheckedMembers):
        WebRouterProvider().search("attention")


def test_webrouter_real_selected_backend_refuses_environment_key(monkeypatch, tmp_path) -> None:
    httpx = pytest.importorskip("httpx")
    web_router = pytest.importorskip("web_router")
    from deeptutor.services.search.providers.webrouter import WebRouterProvider

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "synthetic-ambient-brave")

    def forbid_network(*args, **kwargs):
        pytest.fail("An environment-only key must not reach HTTP")

    monkeypatch.setattr(httpx.Client, "send", forbid_network)
    with pytest.raises(web_router.ConfigurationError, match="api_key"):
        WebRouterProvider(backend="brave").search("attention")


def test_webrouter_explicit_key_requires_a_backend() -> None:
    from deeptutor.services.search.providers.webrouter import WebRouterProvider

    with pytest.raises(ValueError, match="backend name"):
        WebRouterProvider(api_key="synthetic-explicit-key").search("attention")


# --------------------------------------------------------------------------
# DeepSeek: the standalone SERP engine (`POST /v1/tools/search`), separate
# from DeepSeek's model-side web_search tool. Billed per request, so a missing
# key raises instead of falling through to DuckDuckGo.
# --------------------------------------------------------------------------

_DEEPSEEK_BODY: dict[str, Any] = {
    "results": [
        {
            "rerank_score": 2.4,
            "title": "DeepSeek V4 model released",
            "url": "https://example.com/deepseek-v4",
            "snippet": "DeepSeek V4 is now available, with tool calling support.",
            "summary": "DeepSeek has released the V4 model. The release adds improved tool calling.",
            "content": "",
            "site_name": "Example News",
            "site_icon": "https://example.com/favicon.ico",
            "date": "2026-06-01T00:00:00+00:00",
            "authority": 3,
        },
        # Bare row: no summary, no site_name — the model-facing blurb falls
        # back to `snippet` and the source to the URL host.
        {
            "title": "Bare row",
            "url": "https://example.org/bare",
            "snippet": "Snippet only",
        },
    ]
}


@pytest.fixture
def deepseek_calls(monkeypatch):
    captured: list[dict[str, Any]] = []

    def _post(url: str, **kwargs: Any) -> _FakeResponse:
        captured.append({"method": "POST", "url": url, **kwargs})
        return _FakeResponse(_DEEPSEEK_BODY)

    class _FakeRequests:
        post = staticmethod(_post)

    monkeypatch.setattr("deeptutor.services.search.providers.deepseek.requests", _FakeRequests)
    return captured


def test_deepseek_rejects_missing_key_before_network(deepseek_calls, monkeypatch) -> None:
    from deeptutor.services.search.providers.deepseek import DeepSeekProvider

    monkeypatch.setattr(DeepSeekProvider, "_get_api_key", lambda self: "")
    with pytest.raises(ValueError, match="requires an API key"):
        DeepSeekProvider(proxy=PROXY).search("attention")
    assert deepseek_calls == []


def test_deepseek_posts_bearer_query_count_and_need_content(deepseek_calls) -> None:
    from deeptutor.services.search.providers.deepseek import DeepSeekProvider

    DeepSeekProvider(api_key="k").search("attention", max_results=3)
    DeepSeekProvider(api_key="k").search("attention", max_results=3, need_content=True)

    default_call, content_call = deepseek_calls[-2:]
    assert default_call["url"] == "https://api.deepseek.com/v1/tools/search"
    assert default_call["headers"]["Authorization"] == "Bearer k"
    assert default_call["json"] == {"query": "attention", "count": 3, "need_content": False}
    assert content_call["json"]["need_content"] is True


def test_deepseek_prefers_summary_and_carries_ranking_attributes(deepseek_calls) -> None:
    from deeptutor.services.search.providers.deepseek import DeepSeekProvider

    response = DeepSeekProvider(api_key="k").search("attention", max_results=2)

    assert response.provider == "deepseek"
    assert response.answer == ""
    assert response.model == "deepseek-search"
    first, second = response.search_results
    assert first.title == "DeepSeek V4 model released"
    assert (
        first.snippet
        == "DeepSeek has released the V4 model. The release adds improved tool calling."
    )
    assert first.source == "Example News"
    assert first.date == "2026-06-01T00:00:00+00:00"
    assert first.attributes == {"authority": 3, "rerank_score": 2.4}
    assert second.snippet == "Snippet only"
    assert second.source == "example.org"
    assert second.attributes == {}
    citation = response.citations[0]
    assert citation.reference == "[1]"
    assert citation.icon == "https://example.com/favicon.ico"
    assert citation.website == "Example News"


def test_deepseek_keeps_page_markdown_when_present(monkeypatch) -> None:
    body = {
        "results": [
            {
                "title": "Page",
                "url": "https://e/1",
                "snippet": "s",
                "summary": "long summary",
                "content": "# Page\n\nbody markdown",
            }
        ]
    }

    class _FakeRequests:
        @staticmethod
        def post(url: str, **kwargs: Any) -> _FakeResponse:
            return _FakeResponse(body)

    monkeypatch.setattr("deeptutor.services.search.providers.deepseek.requests", _FakeRequests)

    from deeptutor.services.search.providers.deepseek import DeepSeekProvider

    response = DeepSeekProvider(api_key="k").search("q", need_content=True)
    (row,) = response.search_results
    assert row.snippet == "long summary"
    assert row.content == "# Page\n\nbody markdown"
    assert response.citations[0].content == "# Page\n\nbody markdown"


def test_deepseek_metadata_comes_from_the_spec_table() -> None:
    from deeptutor.services.config import SEARCH_PROVIDERS
    from deeptutor.services.search.providers import list_providers
    from deeptutor.services.search.providers.deepseek import DeepSeekProvider

    spec = SEARCH_PROVIDERS["deepseek"]
    assert "deepseek" in list_providers()
    assert DeepSeekProvider.display_name == spec.label
    assert DeepSeekProvider.requires_api_key is True
    assert DeepSeekProvider.supports_answer is False
    # Paid per-request engine: never quietly turn a billed key into DuckDuckGo.
    assert spec.soft_fallback is False


@pytest.mark.parametrize("status", [401, 402, 429])
def test_deepseek_surfaces_http_errors(monkeypatch, status) -> None:
    class _ErrorResponse:
        text = "error body"

        def __init__(self) -> None:
            self.status_code = status

        def json(self) -> dict[str, Any]:
            return {}

    class _FakeRequests:
        @staticmethod
        def post(url: str, **kwargs: Any) -> _ErrorResponse:
            return _ErrorResponse()

    monkeypatch.setattr("deeptutor.services.search.providers.deepseek.requests", _FakeRequests)

    from deeptutor.services.search.providers.deepseek import DeepSeekProvider

    with pytest.raises(Exception, match=f"{status} - error body"):
        DeepSeekProvider(api_key="k").search("q")


def test_perplexity_client_sends_integration_header() -> None:
    from perplexity._models import FinalRequestOptions

    from deeptutor.services.search.providers.perplexity import PerplexityProvider

    client = PerplexityProvider(api_key="test").client
    request = client._build_request(
        FinalRequestOptions.construct(method="post", url="/chat/completions", json_data={})
    )
    assert request.url.host == "api.perplexity.ai"
    assert request.headers["X-Pplx-Integration"] == "deeptutor"


# --------------------------------------------------------------------------
# google-browser-scraper: a self-hosted `serve` endpoint answering SerpApi-shaped
# JSON. A blocked page arrives as HTTP 200 with an error status, and has to
# raise so web_search can fall through to the next provider.
# --------------------------------------------------------------------------


def _gbs_page(status: str = "Success", verdict: str = "results", rows=None) -> dict[str, Any]:
    return {
        "search_metadata": {"status": status, "page_verdict": verdict},
        "search_parameters": {"engine": "google", "q": "q", "page": 1},
        "organic_results": rows or [],
    }


@pytest.fixture
def gbs(monkeypatch):
    """Capture GETs to the scraper and answer with whatever `gbs.body` holds."""

    class _State:
        body: Any = _gbs_page()
        status_code = 200
        calls: list[dict[str, Any]] = []

    state = _State()

    def _get(url: str, **kwargs: Any) -> _FakeResponse:
        state.calls.append({"url": url, **kwargs})
        response = _FakeResponse(state.body)
        response.status_code = state.status_code
        return response

    class _FakeRequests:
        get = staticmethod(_get)
        HTTPError = __import__("requests").HTTPError
        exceptions = __import__("requests").exceptions

    monkeypatch.setattr(
        "deeptutor.services.search.providers.google_browser_scraper.requests", _FakeRequests
    )
    return state


def test_gbs_queries_search_json_with_key_proxy_and_cap(gbs) -> None:
    from deeptutor.services.search.providers.google_browser_scraper import (
        GoogleBrowserScraperProvider,
    )

    gbs.body = _gbs_page(
        rows=[
            {"position": i, "title": f"T{i}", "link": f"https://e.example/{i}", "snippet": "s"}
            for i in range(1, 9)
        ]
    )
    provider = GoogleBrowserScraperProvider(api_key="k", proxy=PROXY)
    response = provider.search("q", base_url="http://127.0.0.1:8000/", max_results=3)

    call = gbs.calls[-1]
    assert call["url"] == "http://127.0.0.1:8000/search.json"
    assert call["params"] == {"q": "q"}
    assert call["headers"]["Authorization"] == "Bearer k"
    assert call["proxies"] == {"http": PROXY, "https": PROXY}
    assert call["timeout"] >= 60
    assert [r.url for r in response.search_results] == [
        "https://e.example/1",
        "https://e.example/2",
        "https://e.example/3",
    ]
    assert [c.reference for c in response.citations] == ["[1]", "[2]", "[3]"]
    assert response.provider == "google_browser_scraper"


def test_gbs_sends_no_key_when_none_is_set(gbs) -> None:
    from deeptutor.services.search.providers.google_browser_scraper import (
        GoogleBrowserScraperProvider,
    )

    GoogleBrowserScraperProvider(api_key="").search("q", base_url="localhost:8000")
    call = gbs.calls[-1]
    assert call["url"] == "http://localhost:8000/search.json"
    assert "Authorization" not in call["headers"]
    assert "proxies" not in call


def test_gbs_skips_rows_without_a_web_link(gbs) -> None:
    from deeptutor.services.search.providers.google_browser_scraper import (
        GoogleBrowserScraperProvider,
    )

    gbs.body = _gbs_page(
        rows=[
            {
                "title": "Unresolved",
                "link": None,
                "redirect_link": "https://www.google.com/url?q=x",
            },
            {"title": "Kept", "link": "https://kept.example", "snippet": "s", "date": "2 days ago"},
            {"title": "Local", "link": "file:///etc/passwd"},
        ]
    )
    response = GoogleBrowserScraperProvider(api_key="").search("q", base_url="http://h:8000")
    assert [(r.title, r.url, r.date) for r in response.search_results] == [
        ("Kept", "https://kept.example", "2 days ago")
    ]
    assert response.citations[0].id == 1


def test_gbs_reports_a_blocked_page_instead_of_no_results(gbs) -> None:
    from deeptutor.services.search.providers.google_browser_scraper import (
        GoogleBrowserScraperError,
        GoogleBrowserScraperProvider,
    )

    gbs.body = _gbs_page(status="Error", verdict="captcha")
    with pytest.raises(GoogleBrowserScraperError, match="captcha"):
        GoogleBrowserScraperProvider(api_key="").search("q", base_url="http://h:8000")


def test_gbs_http_errors_keep_the_status_without_the_body(gbs) -> None:
    import requests

    from deeptutor.services.search.providers.google_browser_scraper import (
        GoogleBrowserScraperProvider,
    )

    gbs.status_code = 401
    gbs.body = {"error": "missing or wrong api_key"}
    with pytest.raises(requests.HTTPError) as excinfo:
        GoogleBrowserScraperProvider(api_key="k").search("q", base_url="http://h:8000")
    assert "401" in str(excinfo.value)
    assert "missing or wrong" not in str(excinfo.value)


def test_gbs_requires_a_valid_base_url() -> None:
    import requests

    from deeptutor.services.search.providers.google_browser_scraper import (
        GoogleBrowserScraperProvider,
    )

    provider = GoogleBrowserScraperProvider(api_key="")
    with pytest.raises(ValueError, match="base_url"):
        provider.search("q")
    with pytest.raises(requests.exceptions.InvalidURL):
        provider.search("q", base_url="ftp://h:8000")


def test_gbs_metadata_comes_from_the_spec_table() -> None:
    from deeptutor.services.config import SEARCH_PROVIDERS, search_missing_credential
    from deeptutor.services.search.providers import list_providers
    from deeptutor.services.search.providers.google_browser_scraper import (
        GoogleBrowserScraperProvider,
    )

    spec = SEARCH_PROVIDERS["google_browser_scraper"]
    assert "google_browser_scraper" in list_providers()
    assert GoogleBrowserScraperProvider.display_name == spec.label
    assert GoogleBrowserScraperProvider.requires_api_key is False
    assert GoogleBrowserScraperProvider.supports_answer is False
    assert search_missing_credential("google_browser_scraper", "", "") == "base_url"


# --------------------------------------------------------------------------
# Zhipu's request engine is configurable (issue #2617): the search profile's
# `search_engine`/`engine` field flows in through the constructor kwargs.
# Preserve all previously supported engine IDs; only unknown values fall back.
# --------------------------------------------------------------------------


def test_zhipu_defaults_to_search_std(new_calls) -> None:
    """No configuration anywhere: the payload carries the historical engine."""
    provider = _provider_class("zhipu", "ZhipuProvider")(api_key="k")
    response = provider.search("q", max_results=3)
    assert new_calls[-1]["json"]["search_engine"] == "search_std"
    assert response.model == "search_std"


def test_zhipu_provider_config_selects_search_pro(new_calls) -> None:
    zhipu = _provider_class("zhipu", "ZhipuProvider")
    # What the Settings > Search profile flows in as a constructor kwarg.
    response = zhipu(api_key="k", search_engine="search_pro").search("q")
    assert new_calls[-1]["json"]["search_engine"] == "search_pro"
    assert response.model == "search_pro"
    # `engine` is accepted as the config alias...
    zhipu(api_key="k", engine="search_pro").search("q")
    assert new_calls[-1]["json"]["search_engine"] == "search_pro"
    # ...and an explicit call-time value wins over the config.
    zhipu(api_key="k", search_engine="search_pro").search("q", search_engine="search_std")
    assert new_calls[-1]["json"]["search_engine"] == "search_std"


@pytest.mark.parametrize("engine", ["search_pro_sogou", "search_pro_quark"])
def test_zhipu_preserves_existing_engine_profiles_and_request_overrides(new_calls, engine) -> None:
    zhipu = _provider_class("zhipu", "ZhipuProvider")
    for config in ({"search_engine": engine}, {"engine": engine}):
        response = zhipu(api_key="k", **config).search("q")
        assert new_calls[-1]["json"]["search_engine"] == engine
        assert response.model == engine
    zhipu(api_key="k", search_engine="search_std").search("q", search_engine=engine)
    assert new_calls[-1]["json"]["search_engine"] == engine


def test_zhipu_invalid_engine_warns_and_falls_back(new_calls, caplog) -> None:
    zhipu = _provider_class("zhipu", "ZhipuProvider")
    with caplog.at_level(logging.WARNING):
        zhipu(api_key="k").search("q", search_engine="totally-bogus")
    assert new_calls[-1]["json"]["search_engine"] == "search_std"
    warnings = [
        record.getMessage() for record in caplog.records if "search_engine" in record.getMessage()
    ]
    assert len(warnings) == 1
    assert "totally-bogus" in warnings[0]


# --------------------------------------------------------------------------
# Olostep: POST /v1/searches with a Bearer key; `limit` is 1-25.
# --------------------------------------------------------------------------

_OLOSTEP_BODY: dict[str, Any] = {
    "id": "search_abc123",
    "object": "search",
    "query": "spaced repetition",
    "credits_consumed": 15,
    "result": {
        "links": [
            {
                "url": "https://example.com/guide",
                "title": "Spaced Repetition Guide",
                "description": "  How spacing reviews improves recall.  ",
            },
            {"title": "No URL row", "description": "dropped"},
            "not a row",
            {"url": "javascript:alert(1)", "title": "Script row"},
            {"url": "https://example.org/second", "title": None, "description": ["x"]},
            {"url": "https://example.net/third", "title": "Third", "description": "t"},
        ],
    },
}


@pytest.fixture
def olostep_calls(monkeypatch):
    captured: list[dict[str, Any]] = []

    def _post(url: str, **kwargs: Any) -> _FakeResponse:
        captured.append({"method": "POST", "url": url, **kwargs})
        return _FakeResponse(_OLOSTEP_BODY)

    class _FakeRequests:
        post = staticmethod(_post)

    monkeypatch.setattr("deeptutor.services.search.providers.olostep.requests", _FakeRequests)
    return captured


def test_olostep_sends_bearer_key_query_and_limit(olostep_calls) -> None:
    from deeptutor.services.search.providers.olostep import OlostepProvider

    OlostepProvider(api_key="k", proxy=PROXY).search("spaced repetition", max_results=4)

    call = olostep_calls[-1]
    assert call["method"] == "POST"
    assert call["url"] == "https://api.olostep.com/v1/searches"
    assert call["headers"]["Authorization"] == "Bearer k"
    assert call["json"] == {"query": "spaced repetition", "limit": 4}
    assert call["proxies"] == {"http": PROXY, "https": PROXY}


@pytest.mark.parametrize(("asked", "sent"), [(50, 25), (0, 1), (-3, 1)])
def test_olostep_clamps_limit_to_the_api_range(olostep_calls, asked, sent) -> None:
    from deeptutor.services.search.providers.olostep import OlostepProvider

    OlostepProvider(api_key="k").search("q", max_results=asked)
    assert olostep_calls[-1]["json"]["limit"] == sent


def test_olostep_forwards_domain_filters_only_when_given(olostep_calls) -> None:
    from deeptutor.services.search.providers.olostep import OlostepProvider

    OlostepProvider(api_key="k").search(
        "q", include_domains=["arxiv.org"], exclude_domains=("pinterest.com",)
    )
    body = olostep_calls[-1]["json"]
    assert body["include_domains"] == ["arxiv.org"]
    assert body["exclude_domains"] == ["pinterest.com"]

    OlostepProvider(api_key="k").search("q", include_domains=[], exclude_domains=None)
    assert set(olostep_calls[-1]["json"]) == {"query", "limit"}


def test_olostep_maps_links_and_drops_rows_without_http_urls(olostep_calls) -> None:
    from deeptutor.services.search.providers.olostep import OlostepProvider

    response = OlostepProvider(api_key="k").search("spaced repetition", max_results=5)

    assert response.provider == "olostep"
    assert response.answer == ""
    assert response.model == "olostep-search"
    first, second, third = response.search_results
    assert (first.title, first.url, first.snippet, first.source) == (
        "Spaced Repetition Guide",
        "https://example.com/guide",
        "How spacing reviews improves recall.",
        "example.com",
    )
    # A missing title falls back to the URL; a non-string description is ignored.
    assert (second.title, second.snippet, second.source) == (
        "https://example.org/second",
        "",
        "example.org",
    )
    assert third.url == "https://example.net/third"
    assert [c.reference for c in response.citations] == ["[1]", "[2]", "[3]"]
    assert response.citations[0].website == "example.com"
    assert response.usage == {"credits_used": 15}
    assert response.metadata == {"finish_reason": "stop", "search_id": "search_abc123"}


def test_olostep_trims_long_descriptions_to_a_snippet(monkeypatch) -> None:
    from deeptutor.services.search.providers.olostep import SNIPPET_CHARS, OlostepProvider

    words = " ".join(f"word{i}" for i in range(400))
    body = {"result": {"links": [{"url": "https://example.com/a", "description": words}]}}

    class _FakeRequests:
        @staticmethod
        def post(url: str, **kwargs: Any) -> _FakeResponse:
            return _FakeResponse(body)

    monkeypatch.setattr("deeptutor.services.search.providers.olostep.requests", _FakeRequests)

    snippet = OlostepProvider(api_key="k").search("q").search_results[0].snippet
    assert len(snippet) <= SNIPPET_CHARS + 1
    assert snippet.endswith("…")
    assert words.startswith(snippet[:-1])
    assert snippet[:-1].split()[-1] in words.split()


def test_olostep_metadata_comes_from_the_spec_table() -> None:
    from deeptutor.services.config import SEARCH_PROVIDERS
    from deeptutor.services.search.providers import list_providers
    from deeptutor.services.search.providers.olostep import OlostepProvider

    spec = SEARCH_PROVIDERS["olostep"]
    assert "olostep" in list_providers()
    assert OlostepProvider.display_name == spec.label == "Olostep"
    assert OlostepProvider.requires_api_key is True
    assert OlostepProvider.supports_answer is False


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (401, {"object": "error", "code": "invalid_api_key"}),
        (402, {"object": "error", "code": "credits_exhausted"}),
        (200, {"result": {}}),
        (200, ["not", "an", "object"]),
        (200, None),
    ],
)
def test_olostep_surfaces_errors(monkeypatch, status, body) -> None:
    class _Response:
        status_code = status
        text = "upstream said no"

        def json(self) -> Any:
            if body is None:
                raise ValueError("Expecting value")
            return body

    class _FakeRequests:
        @staticmethod
        def post(url: str, **kwargs: Any) -> _Response:
            return _Response()

    monkeypatch.setattr("deeptutor.services.search.providers.olostep.requests", _FakeRequests)

    from deeptutor.services.search.providers.olostep import OlostepProvider

    with pytest.raises(Exception, match="Olostep API error"):
        OlostepProvider(api_key="k").search("q")
