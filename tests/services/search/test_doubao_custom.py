from types import SimpleNamespace

from deeptutor.services.search.providers import get_provider


def test_custom_search_returns_serp_citations(monkeypatch):
    provider = get_provider("doubao_custom", api_key="test")

    def post(url, **kwargs):
        assert url == "https://open.feedcoopapi.com/search_api/web_search"
        assert kwargs["headers"]["Authorization"] == "Bearer test"
        assert kwargs["json"]["SearchType"] == "web" and kwargs["json"]["Count"] == 50
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "Result": {
                    "WebResults": [
                        {"Title": "A", "Url": "https://example.org", "Snippet": "B", "Summary": "C"}
                    ]
                }
            },
        )

    monkeypatch.setattr("requests.post", post)
    result = provider.search("query", max_results=60)
    assert result.search_results[0].content == "C"
    assert result.citations[0].url == "https://example.org"
    assert result.provider == "doubao_custom"
