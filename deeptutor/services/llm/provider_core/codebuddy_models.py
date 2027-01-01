"""Model catalog lookup for CodeBuddy.

The cloud has no public model-list route, so the catalog comes from the config
the CodeBuddy CLI caches on disk. The CLI subprocess probe is only used as a
fallback, and ``default`` resolves on every deployment.

The cached product config lists every model the *product* knows about, which is
not necessarily what the signed-in account can call. A runtime availability
probe narrows that list to models which actually answer; see
``codebuddy_model_probe``. When the probe cannot reach a reliable verdict the
catalog is returned untouched.
"""

from __future__ import annotations

import importlib.util

from deeptutor.services.codebuddy_credentials import FALLBACK_MODEL_CATALOG, cached_model_catalog
from deeptutor.services.llm.provider_core.codebuddy_model_probe import available_codebuddy_models


async def fetch_codebuddy_models_with_source(
    api_key: str | None = None,
    *,
    ask: bool = True,
) -> tuple[list[str], str]:
    """Return ``(models, source)`` where ``source`` is ``"cache"``, ``"cli"``, or ``"fallback"``.

    ``ask`` allows the availability probe, which sends chat requests.
    """
    cached = cached_model_catalog()
    if cached:
        # Availability verdicts belong to the local login. A key can identify
        # another user, and read-only discovery must label cached data as such.
        if api_key or not ask:
            return cached, "cache"
        probed = await available_codebuddy_models(api_key, candidates=cached, ask=ask)
        if probed is not None:
            return probed, "cli"
        return cached, "cache"

    if importlib.util.find_spec("codebuddy_agent_sdk") is not None:
        from deeptutor.services.llm.provider_core.codebuddy_provider import (
            fetch_codebuddy_models as fetch_via_cli,
        )

        try:
            models = await fetch_via_cli(api_key)
        except Exception:  # noqa: BLE001 - CLI probe is best effort
            models = []
        if models:
            return models, "cli"

    return list(FALLBACK_MODEL_CATALOG), "fallback"


async def fetch_codebuddy_models(api_key: str | None = None) -> list[str]:
    """Return the model ids available to the signed-in CodeBuddy account."""
    models, _ = await fetch_codebuddy_models_with_source(api_key)
    return models


__all__ = ["fetch_codebuddy_models", "fetch_codebuddy_models_with_source"]
