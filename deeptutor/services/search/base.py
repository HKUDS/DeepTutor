"""
Web Search Base Provider - Abstract base class for all search providers

This module defines the BaseSearchProvider class that all search providers must inherit from.
Providers read credentials from data/user/settings/model_catalog.json.
"""

from abc import ABC, abstractmethod
import logging
from typing import Any

import requests

from deeptutor.services.config import search_provider_credentials

from .types import Citation, SearchResult, WebSearchResponse

# Legacy name retained for provider metadata only.
SEARCH_API_KEY_ENV = "SEARCH_API_KEY"


class SearchProviderError(RuntimeError):
    """The provider answered, but reported a failure or sent something unusable."""


def text(value: Any) -> str:
    """A field as text: providers send ``null`` for what a page does not have."""
    return "" if value is None else str(value)


def rows_of(value: Any) -> list[dict[str, Any]]:
    """The records in *value*, whatever else a provider put there."""
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def clamp(count: Any, most: int) -> int:
    """The requested result count, kept inside what the provider accepts."""
    return max(1, min(int(count), most))


def _reason(payload: Any) -> str:
    """The message inside an error body; every vendor nests it differently."""
    if isinstance(payload, str):
        return payload
    if isinstance(payload, list):
        return "; ".join(filter(None, map(_reason, payload)))
    if isinstance(payload, dict):
        for key in ("error", "Error", "detail", "message", "Message", "msg", "readableMessage"):
            if found := _reason(payload.get(key)):
                return found
    return ""


class BaseSearchProvider(ABC):
    """Abstract base class for search providers.

    Providers use the active Search profile from Settings > Search.
    Each provider has its own BASE_URL defined as a class constant.
    """

    name: str = "base"
    display_name: str = "Base Provider"
    description: str = ""
    requires_api_key: bool = True
    supports_answer: bool = False  # Whether provider generates LLM answers
    BASE_URL: str = ""  # Each provider defines its own endpoint
    API_KEY_ENV_VARS: tuple[str, ...] = (SEARCH_API_KEY_ENV,)

    def __init__(self, api_key: str | None = None, **kwargs: Any) -> None:
        """
        Initialize the provider.

        Args:
            api_key: API key for the provider. If not provided, use the active Search profile.
            **kwargs: Additional configuration options.
        """
        self.logger = logging.getLogger(__name__)
        self.api_key = api_key or self._get_api_key()
        self.config = kwargs
        self.proxy = kwargs.get("proxy")

    def _get_api_key(self) -> str:
        """Get the API key from this provider's own search profile.

        Looked up by provider rather than off the active profile, so a provider
        that is configured but not currently active still finds its own key
        instead of borrowing another vendor's.
        """
        key, _ = search_provider_credentials(self.name)
        if self.requires_api_key and not key:
            raise ValueError(f"{self.name} requires an api_key in Settings > Search.")
        return key

    def _transport(self) -> dict[str, Any]:
        """The configured proxy, as ``requests`` takes it."""
        return {"proxies": {"http": self.proxy, "https": self.proxy}} if self.proxy else {}

    def _failure(self, payload: Any, fallback: str = "") -> str:
        """Say what went wrong, briefly and without the submitted key."""
        reason = " ".join((_reason(payload) or fallback).split())
        if self.api_key:
            reason = reason.replace(self.api_key, "***")
        return reason[:300] or "no details"

    def _read(self, response: Any) -> dict[str, Any]:
        """The JSON object in *response*; an HTTP error keeps its status."""
        try:
            payload = response.json()
        except (AttributeError, ValueError):
            payload = None
        if response.status_code != 200:
            reason = self._failure(payload, getattr(response, "text", ""))
            raise requests.HTTPError(
                f"{self.display_name} API error: {response.status_code} - {reason}",
                response=response,
            )
        if not isinstance(payload, dict):
            raise SearchProviderError(f"{self.display_name} API error: response was not valid JSON")
        return payload

    def _respond(
        self,
        query: str,
        results: list[SearchResult],
        *,
        model: str,
        extras: list[dict[str, Any]] | None = None,
        **fields: Any,
    ) -> WebSearchResponse:
        """The standard response, with one citation per result.

        ``extras`` adds what only a citation holds (icon, website) row by row.
        """
        citations = [
            Citation(
                id=index,
                reference=f"[{index}]",
                url=result.url,
                title=result.title,
                snippet=result.snippet,
                date=result.date,
                source=result.source,
                content=result.content,
                **(extras[index - 1] if extras else {}),
            )
            for index, result in enumerate(results, 1)
        ]
        standard: dict[str, Any] = {
            "answer": "",
            "provider": self.name,
            "metadata": {"finish_reason": "stop"},
        }
        return WebSearchResponse(
            query=query,
            model=model,
            citations=citations,
            search_results=results,
            **{**standard, **fields},
        )

    @abstractmethod
    def search(self, query: str, **kwargs: Any) -> WebSearchResponse:
        """
        Execute search and return standardized response.

        Args:
            query: The search query.
            **kwargs: Provider-specific options.

        Returns:
            WebSearchResponse: Standardized search response.
        """
        pass

    def is_available(self) -> bool:
        """
        Check if provider is available (dependencies installed, API key set).

        Returns:
            bool: True if provider is available, False otherwise.
        """
        try:
            if self.requires_api_key and not self.api_key:
                return False
            return True
        except (ValueError, ImportError):
            return False


__all__ = [
    "BaseSearchProvider",
    "SEARCH_API_KEY_ENV",
    "SearchProviderError",
    "clamp",
    "rows_of",
    "text",
]
