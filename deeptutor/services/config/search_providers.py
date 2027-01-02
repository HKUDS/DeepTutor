"""The web-search providers DeepTutor knows, and what each one needs.

The search service speaks one request and one response shape; everything
vendor-specific lives in ``deeptutor/services/search/providers``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SearchProviderSpec:
    """Single web-search-provider metadata entry.

    This table is the ONE place that decides what a search provider is: which
    connection fields it consumes (``requires_api_key`` / ``requires_base_url``),
    what happens when one is missing (``soft_fallback``), and whether it writes
    its own answer or needs :mod:`deeptutor.services.search.consolidation` to
    synthesize one (``supports_answer``).

    ``soft_fallback=False`` marks the paid providers: when their credentials are
    missing we raise instead of quietly running the query through a different
    search engine, so a configured-and-billed provider never turns into
    DuckDuckGo behind the user's back. It also marks the China-hosted providers,
    where the fallback is not merely surprising but unreachable — DuckDuckGo is
    blocked on the networks those are chosen for, so a silent fallback would
    turn "no API key" into a mystery timeout.

    The provider registry (``deeptutor/services/search/providers``), the
    Settings dropdown (``deeptutor/api/routers/settings.py``) and the web
    connection-field form all derive from this table — keep new providers here
    and they show up everywhere at once.
    """

    label: str
    requires_api_key: bool = False
    requires_base_url: bool = False
    soft_fallback: bool = True
    supports_answer: bool = False


# Insertion order is the Settings dropdown order.
SEARCH_PROVIDERS: dict[str, SearchProviderSpec] = {
    "none": SearchProviderSpec(label="None"),
    "brave": SearchProviderSpec(label="Brave", requires_api_key=True),
    "tavily": SearchProviderSpec(label="Tavily", requires_api_key=True, supports_answer=True),
    "jina": SearchProviderSpec(label="Jina", requires_api_key=True),
    "searxng": SearchProviderSpec(label="SearXNG", requires_base_url=True),
    "google_browser_scraper": SearchProviderSpec(
        label="SERP Maven (Google Browser Scraper)", requires_base_url=True
    ),
    "duckduckgo": SearchProviderSpec(label="DuckDuckGo"),
    "you": SearchProviderSpec(label="You.com", requires_api_key=True),
    "webrouter": SearchProviderSpec(label="WebRouter (no proxy support)"),
    "perplexity": SearchProviderSpec(
        label="Perplexity",
        requires_api_key=True,
        soft_fallback=False,
        supports_answer=True,
    ),
    "perplexity_search": SearchProviderSpec(
        label="Perplexity Search", requires_api_key=True, soft_fallback=False
    ),
    "exa": SearchProviderSpec(label="Exa", requires_api_key=True, soft_fallback=False),
    "linkup": SearchProviderSpec(label="Linkup", requires_api_key=True, soft_fallback=False),
    "parallel": SearchProviderSpec(label="Parallel", requires_api_key=True, soft_fallback=False),
    "valyu": SearchProviderSpec(label="Valyu", requires_api_key=True, soft_fallback=False),
    "kagi": SearchProviderSpec(label="Kagi", requires_api_key=True, soft_fallback=False),
    "serper": SearchProviderSpec(label="Serper", requires_api_key=True, soft_fallback=False),
    "serply": SearchProviderSpec(label="Serply", requires_api_key=True, soft_fallback=False),
    "serpapi": SearchProviderSpec(label="SerpApi", requires_api_key=True, soft_fallback=False),
    "searchapi": SearchProviderSpec(label="SearchApi", requires_api_key=True, soft_fallback=False),
    "firecrawl": SearchProviderSpec(label="Firecrawl", requires_api_key=True, soft_fallback=False),
    # China-hosted engines. Doubao is the one that writes its own answer: Ark
    # exposes web search only as a tool on a Doubao model, never standalone.
    "doubao": SearchProviderSpec(
        label="Doubao",
        requires_api_key=True,
        soft_fallback=False,
        supports_answer=True,
    ),
    "doubao_custom": SearchProviderSpec(
        label="Doubao Search Custom",
        requires_api_key=True,
        soft_fallback=False,
    ),
    "bocha": SearchProviderSpec(label="Bocha", requires_api_key=True, soft_fallback=False),
    "zhipu": SearchProviderSpec(label="Zhipu", requires_api_key=True, soft_fallback=False),
    "qianfan": SearchProviderSpec(
        label="Baidu Qianfan", requires_api_key=True, soft_fallback=False
    ),
    "aliyun_iqs": SearchProviderSpec(
        label="Aliyun IQS", requires_api_key=True, soft_fallback=False
    ),
    # DeepSeek's standalone SERP engine (``POST /v1/tools/search``) — usable
    # with any chat LLM, unlike the model-side web_search tool mapping.
    "deepseek": SearchProviderSpec(label="DeepSeek", requires_api_key=True, soft_fallback=False),
    # Kimi's own search, on the key its chat models use.
    "moonshot": SearchProviderSpec(label="Moonshot", requires_api_key=True, soft_fallback=False),
    "tencent_search": SearchProviderSpec(
        label="Tencent Cloud Search", requires_api_key=True, soft_fallback=False
    ),
    "qiniu_search": SearchProviderSpec(
        label="Qiniu Search", requires_api_key=True, soft_fallback=False
    ),
    "specstream": SearchProviderSpec(
        label="SpecStream",
        requires_api_key=True,
        soft_fallback=False,
        supports_answer=True,
    ),
    # An OpenAI model searches with the Responses API's web_search tool and
    # writes the answer. Billed to an API key, so it never falls back either.
    "openai_responses": SearchProviderSpec(
        label="OpenAI Web Search",
        requires_api_key=True,
        soft_fallback=False,
        supports_answer=True,
    ),
}

# The credential-free provider every soft fallback lands on.
SEARCH_FALLBACK_PROVIDER = "duckduckgo"

SUPPORTED_SEARCH_PROVIDERS = frozenset(SEARCH_PROVIDERS)
DEPRECATED_SEARCH_PROVIDERS = frozenset({"baidu", "openrouter"})


def search_provider_spec(provider: str | None) -> SearchProviderSpec | None:
    """Look up a provider's spec, or ``None`` for unknown/deprecated names."""
    return SEARCH_PROVIDERS.get((provider or "").strip().lower())


def supported_search_providers_hint() -> str:
    """Human-readable provider list for error messages and CLI output."""
    return ", ".join(name for name in SEARCH_PROVIDERS if name != "none")
