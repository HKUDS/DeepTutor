"""WebRouter fetch backend — keyless remote extraction with backend fallback.

WebRouter (https://github.com/Nimbleway/webrouter) is an open-source library
that sends one extract call to whichever of its backends can serve it and
falls back to the next one when a backend fails. The default uses only
keyless backends and ignores process-environment credentials
(``use_environment=False``), so selecting it never reuses unrelated server
or LLM keys. Programmatic callers can pick a backend and pass its key
explicitly, for example ``WebRouterFetchProvider(backend="firecrawl",
api_key=key)``; the key reaches only that backend.

The library is imported only when the backend runs. A missing install, a
backend outage or any other routing error is retryable, so ``web_fetch``
falls back to local extraction; a 400/404/413 from the page is a hard
failure, as it is for every backend.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..base import BaseFetchProvider, FetchProviderError, redact_fetch_error
from ..providers import register_fetch_provider

if TYPE_CHECKING:
    from deeptutor.tools.web_fetch import FetchOutcome

_HARD_FAILURE_STATUSES = frozenset({400, 404, 413})


@register_fetch_provider("webrouter")
class WebRouterFetchProvider(BaseFetchProvider):
    """Remote fetch backend backed by WebRouter's extract routing."""

    description = (
        "WebRouter extract with backend fallback (no API key required; "
        "falls back to local on backend errors)."
    )

    def __init__(
        self,
        api_key: str | None = None,
        backend: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.api_key = (api_key or "").strip()
        self.backend = (backend or "auto").strip().lower() or "auto"

    async def fetch(
        self,
        url: str,
        *,
        timeout_s: float = 15.0,
        router_factory: Any = None,
        **_ignored: Any,
    ) -> FetchOutcome:
        from deeptutor.tools.web_fetch import FetchOutcome

        if self.api_key and self.backend == "auto":
            raise FetchProviderError(
                "An explicit WebRouter api_key also requires a backend name.",
                retryable=True,
            )
        provider_config = {self.backend: {"api_key": self.api_key}} if self.api_key else {}
        try:
            factory = router_factory or _default_router_factory()
            async with factory(
                provider=self.backend,
                provider_config=provider_config,
                use_environment=False,
            ) as router:
                response = await router.extract(
                    url, format="markdown", timeout=float(timeout_s), data_apis=False
                )
        except ImportError as exc:
            raise FetchProviderError(
                "WebRouter fetch selected but webrouter is not installed (pip install webrouter).",
                retryable=True,
            ) from exc
        except Exception as exc:  # noqa: BLE001 - every routing error is classified here
            status = _failure_status(exc)
            if status in _HARD_FAILURE_STATUSES:
                return FetchOutcome(
                    ok=False, url=url, error=f"HTTP {status} from WebRouter for {url}."
                )
            raise FetchProviderError(
                f"WebRouter fetch failed: {redact_fetch_error(exc, secret=self.api_key)}.",
                retryable=True,
            ) from exc

        document = next(iter(getattr(response, "documents", None) or []), None)
        content = str(getattr(document, "content", "") or "").strip()
        if not content:
            return FetchOutcome(
                ok=False, url=url, error=f"WebRouter returned no content for {url}."
            )
        title = str(getattr(document, "title", "") or "").strip()
        # Like every remote backend, the requested URL is what citations get:
        # only that URL passed the SSRF gate in ``web_fetch``.
        return FetchOutcome(ok=True, markdown=content, url=url, title=title)


def _default_router_factory() -> Any:
    from web_router import AsyncWebRouter

    return AsyncWebRouter


def _failure_status(exc: BaseException) -> int | None:
    """The page's HTTP status from a WebRouter extract failure, if it has one."""
    children = getattr(exc, "url_failures", None)
    providers = getattr(exc, "failures", None)
    if isinstance(providers, dict) and providers:
        statuses = {_failure_status(child) for child in providers.values()}
    elif children:
        statuses = {getattr(child, "status_code", None) for child in children}
    else:
        status = getattr(exc, "status_code", None)
        return status if isinstance(status, int) else None
    return statuses.pop() if len(statuses) == 1 else None


__all__ = ["WebRouterFetchProvider"]
