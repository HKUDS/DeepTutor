"""Waits, retries and result counts DeepTutor applies whichever vendor is in use."""

from deeptutor.services.config.runtime_settings import get_runtime_settings_service


def harness_limit(name: str) -> int:
    """The limit in force for the next call; names are in ``HARNESS_LIMIT_RANGES``.

    Only ``web_search_max_results`` can be unset (``None``); read that one through
    ``provider_runtime.resolve_search_max_results``.
    """
    return get_runtime_settings_service().load_system()[name]


__all__ = ["harness_limit"]
