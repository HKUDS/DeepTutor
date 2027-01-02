"""Canonical MinerU backend names shared by settings, parsing and setup."""

MINERU_MODE_LOCAL = "local"
MINERU_MODE_CLOUD = "cloud"

MINERU_LOCAL_BACKENDS = ("pipeline", "vlm-engine", "hybrid-engine")
MINERU_CLOUD_BACKENDS = ("pipeline", "vlm")
MINERU_UNSUPPORTED_LOCAL_BACKENDS = ("vlm-http-client", "hybrid-http-client")
MINERU_DEFAULT_LOCAL_BACKEND = "hybrid-engine"
MINERU_DEFAULT_CLOUD_BACKEND = "pipeline"

_LEGACY_LOCAL_BACKENDS = {"vlm": "vlm-engine", "hybrid": "hybrid-engine"}
_MODEL_DOWNLOAD_TYPES = {"pipeline": "pipeline", "vlm-engine": "vlm", "hybrid-engine": "all"}


def default_mineru_backend(mode: str) -> str:
    return (
        MINERU_DEFAULT_CLOUD_BACKEND if mode == MINERU_MODE_CLOUD else MINERU_DEFAULT_LOCAL_BACKEND
    )


def allowed_mineru_backends(mode: str) -> tuple[str, ...]:
    return MINERU_CLOUD_BACKENDS if mode == MINERU_MODE_CLOUD else MINERU_LOCAL_BACKENDS


def canonical_mineru_backend(mode: str, value: str) -> str:
    """Accept released local aliases while persisting MinerU's CLI names."""
    backend = str(value or "").strip().lower()
    if mode == MINERU_MODE_LOCAL:
        backend = _LEGACY_LOCAL_BACKENDS.get(backend, backend)
    if backend not in allowed_mineru_backends(mode):
        raise ValueError(
            f"MinerU {mode} mode supports: {', '.join(allowed_mineru_backends(mode))}."
        )
    return backend


def mineru_model_download_type(backend: str) -> str:
    return _MODEL_DOWNLOAD_TYPES[canonical_mineru_backend(MINERU_MODE_LOCAL, backend)]
