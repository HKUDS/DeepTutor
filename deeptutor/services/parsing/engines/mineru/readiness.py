"""MinerU model-readiness probe — the "no silent download" gate.

The MinerU CLI auto-downloads multi-GB model weights on first local parse, and
DeepTutor cannot stop the CLI itself from doing so. So the gate lives one level
up: a local parse is only allowed to start when models are already present *or*
the user explicitly enabled ``allow_local_model_download``. Detection is
best-effort and **fail-closed** — if we cannot confirm models exist, we treat
them as missing so the default stays "no download" (a false negative just costs
one extra click; a false positive would permit the silent pull we are avoiding).
"""

from __future__ import annotations

import os
from pathlib import Path

from ...base import ReadinessReport
from .config import MinerUConfig, MinerUError
from .formats import MINERU_INSTALL_COMMAND

# MinerU's ModelScope/Hugging Face repositories are published by OpenDataLab.
# A populated OpenDataLab namespace alone can contain unrelated models.
_MODEL_REPO_PREFIXES = ("mineru", "pdf-extract-kit")


def _is_mineru_model_dir(path: Path) -> bool:
    name = path.name.casefold()
    if path.parent.name.casefold() == "opendatalab":
        return name.startswith(_MODEL_REPO_PREFIXES)
    for prefix in ("models--opendatalab--", "opendatalab--"):
        if name.startswith(prefix):
            return name[len(prefix) :].startswith(_MODEL_REPO_PREFIXES)
    return False


def _hf_hub_dir() -> Path:
    hf_home = os.environ.get("HF_HOME")
    base = Path(hf_home).expanduser() if hf_home else Path.home() / ".cache" / "huggingface"
    return base / "hub"


def _modelscope_dir() -> Path:
    ms = os.environ.get("MODELSCOPE_CACHE")
    return Path(ms).expanduser() if ms else Path.home() / ".cache" / "modelscope" / "hub"


def mineru_models_ready(_source: str = "huggingface") -> bool:
    """Best-effort check for already-downloaded MinerU weights (fail-closed)."""
    try:
        modelscope_root = _modelscope_dir()
        roots = [_hf_hub_dir()]

        # With MODELSCOPE_CACHE set, ModelScope stores downloaded repositories
        # below <cache>/models. Keep scanning the cache root as well for existing
        # installations that use the previously supported flat layout.
        modelscope_models = modelscope_root / "models"
        if modelscope_models.is_dir():
            roots.append(modelscope_models)
        roots.append(modelscope_root)
    except (OSError, RuntimeError):
        # An unreadable cache root — e.g. a container process whose HOME
        # points at another user's home, or a passwd entry without a home —
        # means "cannot confirm", not "the probe crashed". Stay fail-closed.
        return False

    for root in roots:
        try:
            if not root.is_dir():
                continue
            for child in root.iterdir():
                if not child.is_dir():
                    continue
                # ModelScope may use <cache>/models/OpenDataLab/<repo>.
                candidates = child.iterdir() if child.name.casefold() == "opendatalab" else (child,)
                for candidate in candidates:
                    if (
                        candidate.is_dir()
                        and _is_mineru_model_dir(candidate)
                        and any(candidate.iterdir())
                    ):
                        return True
        except Exception:
            continue
    return False


def mineru_readiness(config: MinerUConfig) -> ReadinessReport:
    """Whether a MinerU parse can run now under ``config``."""
    if config.is_cloud:
        if not config.api_keys:
            return ReadinessReport(
                ready=False,
                reason="not_configured",
                message=(
                    "MinerU cloud mode needs an API token. Add it under "
                    "Settings → Document Parsing, or switch to text-only / a local engine."
                ),
            )
        return ReadinessReport(ready=True)

    # Local mode.
    from .backend import _local_parse_options, local_cli_compatibility, local_cli_probe

    cli = local_cli_probe(config.local_cli_path)
    if not cli["found"]:
        return ReadinessReport(
            ready=False,
            reason="cli_missing",
            message=(
                f"MinerU CLI not found. Install it (`{MINERU_INSTALL_COMMAND}`), set its "
                "path in Settings → Document Parsing, or switch to text-only / "
                "cloud / markitdown."
            ),
        )

    try:
        _local_parse_options(cli["path"], config)
    except MinerUError as exc:
        return ReadinessReport(
            ready=False, reason=exc.code or "unsupported_backend", message=str(exc)
        )

    _version, _backends, warning = local_cli_compatibility(cli["path"])

    if config.allow_local_model_download or mineru_models_ready(config.model_download_source):
        return ReadinessReport(ready=True, message=warning)

    return ReadinessReport(
        ready=False,
        reason="models_missing",
        message=(
            "MinerU local models aren't downloaded. Click “Download models”, "
            "enable “Allow local model download”, or switch to text-only / cloud / "
            "markitdown in Settings → Document Parsing."
        ),
    )


__all__ = ["mineru_models_ready", "mineru_readiness"]
