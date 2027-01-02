"""What each search vendor is sent, and how its answer is read.

The harness asks every provider the same question; these tests hold the
translation to the field names, limits and error shapes in the vendors' docs.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests

from deeptutor.services.config import SEARCH_PROVIDERS
from deeptutor.services.config.provider_runtime import ResolvedSearchConfig
from deeptutor.services.search import web_search
from deeptutor.services.search.base import SearchProviderError
from deeptutor.services.search.providers import get_provider

PROXY = "http://127.0.0.1:7890"
PAGE = "https://example.org/page"


class _Response:
    def __init__(self, payload: Any, status: int = 200, text: str = "") -> None:
        self.payload, self.status_code, self.text = payload, status, text

    def json(self) -> Any:
        if self.payload is None:
            raise ValueError("no JSON")
        return self.payload


@pytest.fixture
def web(monkeypatch):
    """Answer every request with ``web.reply`` and keep what was sent."""

    class Web:
        reply: Any = _Response({})

        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def send(self, method: str, url: str, **kwargs: Any) -> _Response:
            self.calls.append({"method": method, "url": url, **kwargs})
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply

        def search(self, name: str, payload: Any, status: int = 200, **kwargs: Any):
            """One search against a fixed reply; the request is ``self.sent``."""
            self.reply = payload if isinstance(payload, _Response) else _Response(payload, status)
            return get_provider(name, api_key="secret-key", proxy=PROXY).search("q", **kwargs)

        @property
        def sent(self) -> dict[str, Any]:
            return self.calls[-1]

    fake = Web()
    monkeypatch.setattr(requests, "get", lambda url, **kw: fake.send("GET", url, **kw))
    monkeypatch.setattr(requests, "post", lambda url, **kw: fake.send("POST", url, **kw))
    return fake


# name -> (URL, key header, request body, reply, the row it becomes)
_BEARER = ("Authorization", "Bearer secret-key")
_ROW = {"title": "T", "url": PAGE}
_VENDORS: dict[str, tuple[str, tuple[str, str], dict[str, Any], Any, dict[str, Any]]] = {
    "exa": (
        "https://api.exa.ai/search",
        ("x-api-key", "secret-key"),
        {"query": "q", "numResults": 2, "contents": {"highlights": True}},
        {"results": [{**_ROW, "publishedDate": "2026-12-01", "highlights": ["a", "b"]}]},
        {"snippet": "a\nb", "date": "2026-12-01"},
    ),
    "moonshot": (
        "https://api.moonshot.cn/v1/tools/search",
        _BEARER,
        {"text_query": "q", "limit": 2, "include_content": False},
        {
            "search_results": [
                {**_ROW, "snippet": "s", "text": "", "date": "2026-12-01", "site_name": "Site"}
            ]
        },
        {"snippet": "s", "date": "2026-12-01", "source": "Site"},
    ),
    "tencent_search": (
        "https://api.wsa.cloud.tencent.com/SearchPro",
        _BEARER,
        {"Query": "q", "Cnt": 10, "Switch": "open_summary", "NeedContent": False},
        {
            "Response": {
                "Pages": [
                    json.dumps({**_ROW, "passage": "s", "date": "2026-12-01", "score": 0.9}),
                    "not json",
                ]
            }
        },
        {"snippet": "s", "date": "2026-12-01", "score": 0.9},
    ),
    "linkup": (
        "https://api.linkup.so/v1/search",
        _BEARER,
        {"q": "q", "depth": "fast", "outputType": "searchResults", "maxResults": 2},
        {
            "results": [
                {"type": "image", "name": "I", "url": "https://example.org/i.png"},
                {"type": "text", "name": "T", "url": PAGE, "content": "s", "publishedAt": None},
            ]
        },
        {"snippet": "s", "date": ""},
    ),
    "parallel": (
        "https://api.parallel.ai/v1/search",
        ("x-api-key", "secret-key"),
        {"search_queries": ["q"], "mode": "fast", "advanced_settings": {"max_results": 2}},
        {"results": [{**_ROW, "publish_date": "2026-12-01", "excerpts": ["a", "b"]}]},
        {"snippet": "a", "content": "a\nb", "date": "2026-12-01"},
    ),
    "kagi": (
        "https://kagi.com/api/v1/search",
        _BEARER,
        {"query": "q", "limit": 2},
        {"data": {"search": [{**_ROW, "snippet": "s", "time": "2026-12-01"}]}},
        {"snippet": "s", "date": "2026-12-01"},
    ),
    "valyu": (
        "https://api.valyu.ai/v1/search",
        ("X-API-Key", "secret-key"),
        {"query": "q", "search_type": "web", "max_num_results": 2},
        {
            "success": True,
            "error": None,
            "results": [{**_ROW, "description": "s", "content": "body", "relevance_score": 0.5}],
        },
        {"snippet": "s", "content": "body", "score": 0.5},
    ),
    "qiniu_search": (
        "https://api.qnaigc.com/v1/search/web",
        _BEARER,
        {"query": "q", "search_type": "web", "max_results": 2},
        {"success": True, "data": {"results": [{**_ROW, "content": "s", "website": "Site"}]}},
        {"snippet": "s", "source": "Site"},
    ),
    "perplexity_search": (
        "https://api.perplexity.ai/search",
        _BEARER,
        {"query": "q", "max_results": 2},
        {"results": [{**_ROW, "snippet": "s", "date": None, "last_updated": "2026-12-02"}]},
        {"snippet": "s", "date": "2026-12-02"},
    ),
}


@pytest.mark.parametrize("name", _VENDORS)
def test_vendor_request_and_result(web, name) -> None:
    url, (header, key), body, reply, expected = _VENDORS[name]
    response = web.search(name, reply, max_results=2)

    assert (web.sent["method"], web.sent["url"], web.sent["json"]) == ("POST", url, body)
    assert web.sent["headers"][header] == key
    assert web.sent["proxies"] == {"http": PROXY, "https": PROXY}
    (row,) = response.search_results
    assert (row.title, row.url) == ("T", PAGE)
    assert {field: getattr(row, field) for field in expected} == expected
    (citation,) = response.citations
    assert (citation.id, citation.url, citation.snippet) == (1, PAGE, row.snippet)
    assert response.answer == ""


@pytest.mark.parametrize("name", [*_VENDORS, "serpapi"])
def test_paid_vendor_never_turns_into_another_engine_without_its_key(name) -> None:
    spec = SEARCH_PROVIDERS[name]
    assert spec.requires_api_key and not spec.soft_fallback and not spec.supports_answer


@pytest.mark.parametrize(
    ("name", "field", "most"),
    [
        ("exa", "numResults", 100),
        ("moonshot", "limit", 20),
        ("linkup", "maxResults", 20),
        ("valyu", "max_num_results", 20),
        ("qiniu_search", "max_results", 50),
        ("perplexity_search", "max_results", 20),
        ("bocha", "count", 50),
        ("tavily", "max_results", 20),
        ("you", "count", 100),
        ("firecrawl", "limit", 100),
    ],
)
def test_requested_count_stays_inside_the_vendor_limit(web, name, field, most) -> None:
    web.search(name, {"success": True, "code": 200}, max_results=500)
    assert web.sent["json"][field] == most


# Failures as the vendors document them, over HTTP or inside a 200.
@pytest.mark.parametrize(
    ("name", "status", "payload"),
    [
        ("exa", 401, {"error": "Invalid key", "tag": "INVALID"}),
        ("moonshot", 401, {"error": {"message": "Invalid key", "code": "x"}}),
        ("linkup", 401, {"statusCode": 401, "error": {"code": "X", "message": "Invalid key"}}),
        ("kagi", 401, {"data": None, "error": [{"code": "x", "message": "Invalid key"}]}),
        ("tavily", 401, {"detail": {"error": "Invalid key"}}),
        ("serply", 401, {"error": {"code": "x", "message": "Invalid key"}}),
        ("bocha", 401, {"code": "401", "message": "Invalid key", "log_id": "r"}),
        ("jina", 401, {"code": 401, "readableMessage": "Invalid key"}),
        ("perplexity", 401, {"error": {"message": "Invalid key"}}),
        ("openai_responses", 401, {"error": {"message": "Invalid key", "code": "x"}}),
    ],
)
def test_http_failures_keep_their_status_and_reason(web, name, status, payload) -> None:
    with pytest.raises(requests.HTTPError, match=f"{status} - Invalid key") as failure:
        web.search(name, payload, status)
    # The connection check reads the status off the response.
    assert failure.value.response.status_code == status


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("valyu", {"success": False, "error": "Out of credits"}),
        ("qiniu_search", {"success": False, "message": "Out of credits"}),
        ("tencent_search", {"Response": {"Error": {"Code": "X", "Message": "Out of credits"}}}),
        (
            "doubao_custom",
            {"ResponseMetadata": {"Error": {"CodeN": 1, "Message": "Out of credits"}}},
        ),
        ("firecrawl", {"success": False, "error": "Out of credits"}),
        ("firecrawl", {"error": "Out of credits"}),
        ("qianfan", {"requestId": "r", "code": 216003, "message": "Out of credits"}),
        ("zhipu", {"error": {"code": "1701", "message": "Out of credits"}}),
        ("serpapi", {"search_metadata": {"status": "Error"}, "error": "Out of credits"}),
        ("openai_responses", {"status": "failed", "error": {"message": "Out of credits"}}),
    ],
)
def test_failures_inside_a_200_are_not_empty_results(web, name, payload) -> None:
    with pytest.raises(SearchProviderError, match="Out of credits"):
        web.search(name, payload)


def test_a_failure_never_repeats_the_key(web) -> None:
    with pytest.raises(requests.HTTPError) as failure:
        web.search("exa", {"error": "bad key secret-key " + "x" * 900}, 401)
    assert "secret-key" not in str(failure.value)
    assert len(str(failure.value)) < 400


def test_a_body_that_is_not_json_is_a_failure(web) -> None:
    with pytest.raises(SearchProviderError, match="not valid JSON"):
        web.search("exa", _Response(None, text="<html>"))


# ---- SerpApi: the key travels in the URL


def test_serpapi_reads_google_rows_and_accepts_an_explained_empty_search(web) -> None:
    done = {"search_metadata": {"status": "Success"}}
    rows = [{"title": f"T{i}", "link": PAGE, "snippet": "s"} for i in range(9)]
    response = web.search("serpapi", {**done, "organic_results": rows}, max_results=3, hl="en")
    assert web.sent["params"] == {
        "engine": "google",
        "q": "q",
        "api_key": "secret-key",
        "hl": "en",
    }
    assert [row.title for row in response.search_results] == ["T0", "T1", "T2"]
    empty = web.search("serpapi", {**done, "error": "Google hasn't returned any results"})
    assert empty.search_results == []


def test_serpapi_keeps_the_key_out_of_connection_errors(web) -> None:
    web.reply = requests.ConnectionError("https://serpapi.com/search.json?api_key=secret-key")
    with pytest.raises(requests.ConnectionError) as failure:
        get_provider("serpapi", api_key="secret-key").search("q")
    assert "secret-key" not in str(failure.value)
    assert failure.value.__cause__ is None and failure.value.__suppress_context__


# ---- Moonshot: two endpoints


def test_moonshot_pro_takes_filters_and_returns_passages(web) -> None:
    reply = {"search_results": [{**_ROW, "chunks": [{"text": "a"}, {"text": "b"}]}]}
    response = web.search("moonshot", reply, mode="pro", sites=["example.org"], max_results=3)
    assert web.sent["url"] == "https://api.moonshot.cn/v1/tools/search_pro"
    assert web.sent["json"] == {"text_query": "q", "limit": 3, "sites": ["example.org"]}
    assert response.search_results[0].content == "a\nb"


@pytest.mark.parametrize("root", ["", "/tools/search"])
def test_moonshot_finds_the_search_next_to_a_chat_address(web, root) -> None:
    web.search("moonshot", {}, base_url=f"https://api.moonshot.ai/v1{root}")
    assert web.sent["url"] == "https://api.moonshot.ai/v1/tools/search"


def test_moonshot_does_not_switch_to_the_pro_search_by_itself(web) -> None:
    with pytest.raises(ValueError, match="pro"):
        web.search("moonshot", {}, sites=["example.org"])
    assert web.calls == []


# ---- Perplexity Agent


def test_perplexity_answers_through_the_agent_endpoint(web) -> None:
    first = {"title": "A", "url": "https://a.example", "snippet": "s", "date": "2026-12-01"}
    again = {**first, "title": "A again"}
    second = {"title": "B", "url": "https://b.example", "snippet": None}
    reply = {
        "status": "completed",
        "model": "some-model",
        "output": [
            {"type": "search_results", "results": [first]},
            {"type": "search_results", "results": [again, second]},
            {"type": "message", "content": [{"type": "output_text", "text": "The answer"}]},
        ],
        "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
    }
    response = web.search("perplexity", reply, max_results=4)

    assert web.sent["url"] == "https://api.perplexity.ai/v1/agent"
    assert web.sent["json"] == {
        "effort": "fast",
        "input": "q",
        "tools": [{"type": "web_search", "max_results": 4}],
    }
    assert web.sent["headers"]["X-Pplx-Integration"] == "deeptutor"
    assert web.sent["proxies"] == {"http": PROXY, "https": PROXY}
    assert response.answer == "The answer"
    assert [row.title for row in response.search_results] == ["A", "B"]
    assert response.usage["total_tokens"] == 10


def test_perplexity_reports_a_failed_run(web) -> None:
    with pytest.raises(SearchProviderError, match="Out of credits"):
        web.search("perplexity", {"status": "failed", "error": {"message": "Out of credits"}})


# ---- OpenAI web search: one Responses call answers and cites together


def _marker(*references: str) -> str:
    """A citation marker as the API writes it into the answer text."""
    return "\ue200cite\ue201" + "".join(references) + "\ue201"


def _cited(
    text: str, *annotations: dict[str, Any], status: str = "completed", searched: bool = True
) -> dict[str, Any]:
    output: list[dict[str, Any]] = []
    if searched:
        output.append({"type": "web_search_call", "id": "ws_1", "status": "completed"})
    output.append(
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": text, "annotations": list(annotations)}],
        }
    )
    return {
        "id": "resp_1",
        "model": "gpt-6-luna",
        "status": status,
        "output": output,
        "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
    }


_PARIS = {"type": "url_citation", "url": "https://a.example/friday", "title": "Friday in Paris"}
_OSLO = {"type": "url_citation", "url": "https://b.example/oslo", "title": "Oslo on Monday"}


def test_openai_web_search_asks_the_responses_api_and_reads_its_citations(web) -> None:
    reply = _cited(
        "Paris saw 18"
        + "\N{DEGREE SIGN}C"
        + _marker("turn0search0")
        + ", as A also notes"
        + _marker("turn0search1")
        + ". Oslo saw 5"
        + "\N{DEGREE SIGN}C"
        + _marker("turn0search2")
        + ".",
        _PARIS,
        _PARIS,  # the same page, cited again from the next sentence
        _OSLO,
    )
    response = web.search("openai_responses", reply, max_results=4)

    assert web.sent["url"] == "https://api.openai.com/v1/responses"
    # OpenAI's tool has no result count, so none is sent.
    assert web.sent["json"] == {
        "model": "gpt-6-luna",
        "input": "q",
        "tools": [{"type": "web_search"}],
    }
    assert web.sent["headers"]["Authorization"] == "Bearer secret-key"
    assert web.sent["proxies"] == {"http": PROXY, "https": PROXY}
    # Each marker became the number of the page it cites, pages counted once.
    assert (
        response.answer
        == "Paris saw 18\N{DEGREE SIGN}C[1], as A also notes[1]. Oslo saw 5\N{DEGREE SIGN}C[2]."
    )
    assert [(c.id, c.reference, c.url, c.title) for c in response.citations] == [
        (1, "[1]", "https://a.example/friday", "Friday in Paris"),
        (2, "[2]", "https://b.example/oslo", "Oslo on Monday"),
    ]
    assert [(row.title, row.source) for row in response.search_results] == [
        ("Friday in Paris", "a.example"),
        ("Oslo on Monday", "b.example"),
    ]
    assert response.model == "gpt-6-luna"
    assert response.usage == {
        "prompt_tokens": 7,
        "completion_tokens": 3,
        "total_tokens": 10,
    }


@pytest.mark.parametrize(
    "text",
    [
        # Two pages behind a single marker.
        "A fact" + _marker("turn0search0turn0search1") + ".",
        # A marker the reply carries no annotation for.
        "A fact" + _marker("turn0search9") + ".",
    ],
)
def test_openai_web_search_drops_markers_it_cannot_line_up(web, text) -> None:
    response = web.search("openai_responses", _cited(text, _PARIS, _OSLO))

    assert response.answer == "A fact."
    # The pages are still listed; only the pointer inside the prose is gone.
    assert [c.url for c in response.citations] == [_PARIS["url"], _OSLO["url"]]


def test_openai_web_search_reads_every_text_block_of_the_message(web) -> None:
    reply = _cited("First" + _marker("turn0search0") + ".")
    reply["output"][1]["content"].append(
        {
            "type": "output_text",
            "text": " Then" + _marker("turn0search1") + ".",
            "annotations": [_OSLO],
        }
    )
    reply["output"][1]["content"][0]["annotations"] = [_PARIS]
    response = web.search("openai_responses", reply)

    assert response.answer == "First[1]. Then[2]."


@pytest.mark.parametrize(
    ("kwargs", "sent"),
    [
        ({}, "gpt-6-luna"),
        ({"search_engine": "gpt-5"}, "gpt-5"),
        ({"model": "gpt-4.1", "search_engine": "gpt-5"}, "gpt-4.1"),
    ],
)
def test_openai_web_search_takes_another_model(web, kwargs, sent) -> None:
    web.search("openai_responses", _cited("Answer", _PARIS), **kwargs)
    assert web.sent["json"]["model"] == sent


def test_openai_web_search_reaches_a_gateway_at_the_address_given(web) -> None:
    web.search(
        "openai_responses",
        _cited("Answer", _PARIS),
        base_url="https://gateway.example/v1/responses",
    )
    assert web.sent["url"] == "https://gateway.example/v1/responses"


def test_openai_web_search_refuses_an_answer_from_memory(web) -> None:
    reply = _cited("The capital of France is Paris.", searched=False)
    with pytest.raises(SearchProviderError, match="without searching the web"):
        web.search("openai_responses", reply)


def test_openai_web_search_refuses_a_reply_that_stopped_short(web) -> None:
    reply = _cited("", status="incomplete")
    reply["incomplete_details"] = {"reason": "content_filter"}
    with pytest.raises(SearchProviderError, match="content_filter"):
        web.search("openai_responses", reply)
    with pytest.raises(SearchProviderError, match="no answer"):
        web.search("openai_responses", {"status": "completed", "output": []})


# ---- Rules that differ inside one vendor


@pytest.mark.parametrize(
    ("engine", "asked", "sent"),
    [
        ("search_std", 5, 5),
        ("search_pro", 60, 50),
        ("search_pro_sogou", 5, 10),
        ("search_pro_sogou", 11, 20),
        ("search_pro_quark", 5, None),
    ],
)
def test_zhipu_counts_follow_the_engine(web, engine, asked, sent) -> None:
    rows = [{"title": "T", "link": PAGE, "content": "s"}] * 60
    response = web.search("zhipu", {"search_result": rows}, search_engine=engine, max_results=asked)
    assert web.sent["json"].get("count") == sent
    assert len(response.search_results) == min(asked, 50)


def test_qianfan_counts_a_chinese_character_twice(web) -> None:
    provider = get_provider("qianfan", api_key="k")
    web.reply = _Response({"references": []})
    for query, kept in [("搜" * 40, 36), ("a" * 80, 72), ("ab" + "搜" * 40, 37)]:
        provider.search(query)
        assert len(web.sent["json"]["messages"][0]["content"]) == kept


def test_doubao_corpus_is_exclusive_and_sets_its_own_size(web) -> None:
    searched = {"output": [{"type": "web_search_call", "status": "completed"}]}
    web.search("doubao", searched, sources=["doubao"], max_results=5, max_keyword=3)
    assert web.sent["json"]["tools"] == [{"type": "web_search", "sources": ["doubao"]}]
    with pytest.raises(ValueError, match="combined"):
        web.search("doubao", searched, sources=["doubao", "douyin"])


def test_doubao_answer_from_memory_is_not_a_search(web) -> None:
    message = {"type": "message", "content": [{"type": "output_text", "text": "From memory"}]}
    with pytest.raises(SearchProviderError, match="without searching"):
        web.search("doubao", {"output": [message]})


def test_doubao_custom_keeps_the_page_text_and_the_summary(web) -> None:
    row = {"Title": "T", "Url": PAGE, "Snippet": "s", "Summary": "long", "Content": "page"}
    response = web.search("doubao_custom", {"Result": {"WebResults": [row]}}, max_results=5)
    assert web.sent["json"]["Filter"] == {"NeedContent": False, "NeedUrl": True}
    (result,) = response.search_results
    assert (result.snippet, result.content) == ("s", "page")
    assert result.attributes == {"summary": "long"}


@pytest.mark.parametrize("window", ["2026-12-01", "2026-11-01..2026-12-01", "oneWeek"])
def test_bocha_accepts_documented_time_windows(web, window) -> None:
    web.search("bocha", {"code": 200, "data": {}}, freshness=window)
    assert web.sent["json"]["freshness"] == window


@pytest.mark.parametrize("window", ["2026-13-01", "2026-12-01..2026-11-01", "2 weeks", "2026"])
def test_bocha_rejects_other_time_windows(web, window) -> None:
    with pytest.raises(ValueError, match="freshness"):
        web.search("bocha", {}, freshness=window)
    assert web.calls == []


def test_tavily_sends_the_key_as_a_header_and_survives_nulls(web) -> None:
    row = {**_ROW, "content": None, "raw_content": None, "published_date": "2026-12-01"}
    response = web.search("tavily", {"answer": None, "results": [row]}, time_range="week")
    assert web.sent["headers"]["Authorization"] == "Bearer secret-key"
    assert "api_key" not in web.sent["json"]
    assert web.sent["json"]["time_range"] == "week"
    assert response.answer == ""
    assert (response.citations[0].snippet, response.citations[0].date) == ("", "2026-12-01")


def test_brave_prefers_the_date_over_the_relative_age(web) -> None:
    row = {**_ROW, "description": None, "page_age": "2026-12-01", "age": "3 weeks ago"}
    response = web.search("brave", {"web": {"results": [row]}}, max_results=40)
    assert web.sent["params"]["count"] == 20
    assert (response.citations[0].date, response.citations[0].snippet) == ("2026-12-01", "")


def test_jina_asks_for_the_count_and_reads_the_publish_time(web) -> None:
    rows = [{**_ROW, "description": "s", "publishedTime": "2026-12-01"}] * 3
    provider = get_provider("jina", api_key="k")
    web.reply = _Response({"data": rows})
    response = provider.search("a/b?c", max_results=2)
    assert web.sent["params"] == {"q": "a/b?c", "num": 2}
    assert [row.date for row in response.search_results] == ["2026-12-01"] * 2


def test_specstream_writes_out_the_items_of_a_list_question(web) -> None:
    rows = [{"name": "One", "page": PAGE, "fields": {"price": "$1"}, "sources": [1]}]
    data = {"kind": "list", "answer": None, "rows": rows, "sources": []}
    response = web.search("specstream", {"data": data})
    assert response.answer == f"- One — price: $1 ({PAGE})"
    assert response.metadata["rows"][0]["sources"] == [1]


def test_searxng_reads_the_engine_and_the_publish_date(web) -> None:
    web.reply = _Response(
        {"results": [{**_ROW, "content": "s", "engine": "bing", "publishedDate": "2026-12-01"}]}
    )
    response = get_provider("searxng").search("q", base_url="https://searx.example")
    assert (response.citations[0].source, response.citations[0].date) == ("bing", "2026-12-01")


def test_scraper_reads_every_page_once(web) -> None:
    def page(*links: str, status: str = "Success") -> dict[str, Any]:
        rows = [{"title": link, "link": link, "snippet": "s"} for link in links]
        return {"search_metadata": {"status": status}, "organic_results": rows}

    first, second = "https://example.org/1", "https://example.org/2"
    web.reply = _Response([page(first), page(first, second), page(status="Error")])
    response = get_provider("google_browser_scraper").search("q", base_url="http://localhost:8000")
    assert [row.url for row in response.search_results] == [first, second]


# ---- DuckDuckGo: the search that needs no setup


@pytest.fixture
def ddgs(monkeypatch):
    import ddgs as package

    class Fake:
        refuse = False
        backends: list[str] = []

        def __init__(self, **_kwargs: Any) -> None:
            pass

        def text(self, _query: str, *, max_results: int, backend: str) -> list[dict[str, str]]:
            Fake.backends.append(backend)
            if Fake.refuse and backend == "duckduckgo":
                raise RuntimeError("202 Ratelimit")
            return [{"title": "T", "href": PAGE, "body": "s"}] * max_results

    Fake.backends = []
    monkeypatch.setattr(package, "DDGS", Fake)
    return Fake


@pytest.mark.parametrize(
    ("refuse", "backends", "source"),
    [(False, ["duckduckgo"], "DuckDuckGo"), (True, ["duckduckgo", "auto"], "example.org")],
)
def test_duckduckgo_names_the_engine_that_answered(ddgs, refuse, backends, source) -> None:
    ddgs.refuse = refuse
    response = get_provider("duckduckgo").search("q", max_results=2)
    assert ddgs.backends == backends
    assert response.metadata["engine"] == backends[-1]
    assert {row.source for row in response.search_results} == {source}


# ---- The harness around the adapters


@pytest.fixture
def configured(monkeypatch):
    def use(name: str, api_key: str = "secret-key", max_results: int = 2) -> None:
        config = ResolvedSearchConfig(
            provider=name, requested_provider=name, api_key=api_key, max_results=max_results
        )
        base = "deeptutor.services.search."
        monkeypatch.setattr(base + "resolve_search_runtime_config", lambda: config)
        monkeypatch.setattr(base + "_get_web_search_config", lambda: {"enabled": True})
        monkeypatch.setattr(base + "search_fallback_candidates", lambda _provider: [])

    return use


def test_an_answer_engine_without_an_answer_still_reports_its_results(web, configured) -> None:
    configured("tavily")
    row = {**_ROW, "content": "The passage", "published_date": "2026-12-01"}
    web.reply = _Response({"answer": None, "results": [row] * 5})
    result = web_search("q")
    assert "The passage" in result["answer"] and "2026-12-01" in result["answer"]
    assert len(result["search_results"]) == len(result["citations"]) == 2


def test_page_text_reaches_the_model_once(web, configured) -> None:
    configured("valyu")
    row = {**_ROW, "description": "The passage", "content": "Start. The passage. " + "x" * 5000}
    web.reply = _Response({"success": True, "results": [row]})
    answer = web_search("q")["answer"]
    assert answer.count("The passage") == 1
    assert answer.count("x") < 2100


def test_a_key_passed_by_the_caller_counts(web, configured) -> None:
    configured("exa", api_key="")
    web.reply = _Response({"results": [_ROW]})
    assert web_search("q", api_key="own-key")["provider"] == "exa"
    assert web.sent["headers"]["x-api-key"] == "own-key"
    with pytest.raises(ValueError, match="exa requires api_key"):
        web_search("q")
