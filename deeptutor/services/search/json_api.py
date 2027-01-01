"""The shape most search APIs share: one JSON request in, ranked rows out."""

from __future__ import annotations

from abc import abstractmethod
from typing import Any

import requests

from .base import BaseSearchProvider, SearchProviderError, clamp, rows_of
from .types import SearchResult, WebSearchResponse


class JsonSearchProvider(BaseSearchProvider):
    """Runs the request; a vendor only says how it asks and how it answers."""

    MAX_RESULTS = 20
    # Vendor options taken from ``search`` keywords, and nothing else.
    OPTIONS: tuple[str, ...] = ()

    def search(
        self, query: str, max_results: int = 5, timeout: int = 30, **kwargs: Any
    ) -> WebSearchResponse:
        """Search the web.

        Args:
            query: Search query.
            max_results: Result cap, kept inside what the vendor accepts.
            timeout: Request timeout in seconds.
            **kwargs: ``base_url`` and the vendor options named in ``OPTIONS``.

        Returns:
            WebSearchResponse: Standardized search response.
        """
        count = clamp(max_results, self.MAX_RESULTS)
        options = {key: kwargs[key] for key in self.OPTIONS if kwargs.get(key) is not None}
        response = requests.post(
            self._endpoint(str(kwargs.get("base_url") or self.BASE_URL), options),
            headers={"Accept": "application/json", **self._auth()},
            json=self._body(query, count, options),
            timeout=timeout,
            **self._transport(),
        )
        data = self._read(response)
        if self._failed(data):
            raise SearchProviderError(f"{self.display_name} API error: {self._failure(data)}")
        rows = rows_of(self._rows(data))[:count]
        return self._respond(
            query,
            [self._result(row) for row in rows],
            model=self.name,
            extras=[self._extra(row) for row in rows],
        )

    def _endpoint(self, base_url: str, options: dict[str, Any]) -> str:
        return base_url

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    @abstractmethod
    def _body(self, query: str, count: int, options: dict[str, Any]) -> dict[str, Any]:
        """The request in the vendor's own field names."""

    def _failed(self, data: dict[str, Any]) -> bool:
        """Whether an HTTP 200 still reports a failure."""
        return bool(data.get("error")) or data.get("success") is False

    @abstractmethod
    def _rows(self, data: dict[str, Any]) -> Any:
        """The list of results inside the vendor's envelope."""

    @abstractmethod
    def _result(self, row: dict[str, Any]) -> SearchResult:
        """One vendor row as a standard result."""

    def _extra(self, row: dict[str, Any]) -> dict[str, Any]:
        """Fields only a citation holds, such as the site's icon."""
        return {}


__all__ = ["JsonSearchProvider"]
