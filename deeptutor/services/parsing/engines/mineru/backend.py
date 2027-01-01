"""Unified MinerU parsing entrypoint.

Hides the local-CLI vs cloud-API split behind one function so callers never
branch on backend. Both branches converge on the
same contract: write MinerU artifacts into a working directory and return its
path. Backend selection comes from ``document_parsing.json`` via
:func:`resolve_mineru_config`.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from deeptutor.services.config.mineru_backends import (
    MINERU_DEFAULT_LOCAL_BACKEND,
    MINERU_LOCAL_BACKENDS,
    canonical_mineru_backend,
)
from deeptutor.utils.process import no_window_kwargs

from .config import (
    MinerUConfig,
    MinerUError,
    resolve_mineru_config,
)
from .formats import (
    MINERU_INSTALL_COMMAND,
    MINERU_PDF_FORMATS,
    MINERU_SUPPORTED_FORMATS,
    mineru_version_is_current,
    unsupported_mineru_version_message,
)
from .local import LocalParseReason, parse_document_with_mineru_result

logger = logging.getLogger(__name__)

# PATH-lookup order matches ``check_mineru_installed`` in local.py so the
# probe reports the same command the parse subprocess will actually use.
_LOCAL_CLI_COMMANDS = ("mineru", "magic-pdf")

#: One actionable message per local-parse failure reason. The install/cloud
#: hint is deliberately limited to ``CLI_MISSING``: a runtime failure must not
#: be reported as a missing installation (issue #1612, outcome 4).
_LOCAL_FAILURE_MESSAGES: dict[LocalParseReason, str] = {
    LocalParseReason.TIMEOUT: "Local MinerU parsing timed out: {detail}",
    LocalParseReason.CANCELLED: "Local MinerU parsing was cancelled: {detail}",
    LocalParseReason.CLI_MISSING: (
        "Local MinerU parsing failed. Ensure MinerU is installed "
        f"(`{MINERU_INSTALL_COMMAND}`) or switch to cloud mode in "
        "Settings → MinerU."
    ),
    LocalParseReason.INPUT_MISSING: (
        "MinerU could not read the source file ({detail}). It may have been "
        "moved or deleted before parsing started."
    ),
    LocalParseReason.UNSUPPORTED_INPUT: (
        "MinerU does not support this input type ({detail}). Supported inputs "
        "are PDF, common raster images, DOCX, PPTX, and XLSX."
    ),
    LocalParseReason.LEGACY_CLI_INPUT: (
        "The legacy magic-pdf CLI only accepts PDF files. Install the current "
        f"MinerU CLI (`{MINERU_INSTALL_COMMAND}`) to parse images, "
        "DOCX, PPTX, or XLSX."
    ),
    LocalParseReason.NONZERO_EXIT: (
        "Local MinerU parsing failed at runtime (the CLI is installed). Last "
        "output:\n{detail}\nCheck the source file, local model files and "
        "available memory, or switch to cloud mode in Settings → MinerU."
    ),
    LocalParseReason.NO_ARTIFACTS: (
        "MinerU finished but produced no output files ({detail}). Check that "
        "local models are downloaded and the output directory is writable, or "
        "switch to cloud mode in Settings → MinerU."
    ),
    LocalParseReason.EXCEPTION: "Local MinerU parsing was interrupted: {detail}",
    LocalParseReason.CLEANUP_FAILED: (
        "MinerU finished parsing, but its process tree did not exit within the "
        "deadline ({detail}). The output was not published because the tree may "
        "still be writing to it."
    ),
}


def parse_document_to_workdir(
    source_path: str | Path,
    output_base: str | Path,
    *,
    config: MinerUConfig | None = None,
    on_output: Callable[[str], None] | None = None,
) -> Path:
    """Parse a MinerU-supported document or image into ``output_base``.

    The current MinerU input set is intentionally validated here as well as in
    :class:`ParseService`, because this module is also used directly by a few
    adapters and tests.
    """
    cfg = config or resolve_mineru_config()
    source_path = Path(source_path)
    suffix = source_path.suffix.lower()
    if suffix not in MINERU_SUPPORTED_FORMATS:
        raise MinerUError(
            f"MinerU does not support {suffix or 'files without an extension'}. "
            "Supported inputs are PDF, common raster images, DOCX, PPTX, and XLSX."
        )
    output_base = Path(output_base)
    output_base.mkdir(parents=True, exist_ok=True)

    if cfg.is_cloud:
        from .cloud import parse_cloud
        from .normalization import working_copy

        logger.info("Parsing %s via MinerU cloud API", source_path.name)
        with working_copy(source_path, output_base, cfg, on_output) as upload_path:
            return parse_cloud(upload_path, output_base, cfg, on_progress=on_output)

    return _parse_local(source_path, output_base, config=cfg, on_output=on_output)


def parse_pdf_to_workdir(
    pdf_path: str | Path,
    output_base: str | Path,
    *,
    config: MinerUConfig | None = None,
    on_output: Callable[[str], None] | None = None,
) -> Path:
    """Parse ``pdf_path`` and return the directory holding MinerU artifacts.

    The returned directory contains the parsed markdown +
    ``*_content_list.json`` (+ ``images/``) in whichever layout the active
    backend produces; :func:`load_parsed_paper` locates the content
    sub-directory regardless. ``on_output`` (if given) receives short progress
    lines from whichever backend runs — raw CLI output locally, task-state
    summaries from the cloud poller. Raises :class:`MinerUError` on failure.
    """
    pdf_path = Path(pdf_path)
    if pdf_path.suffix.lower() not in MINERU_PDF_FORMATS:
        raise MinerUError(f"parse_pdf_to_workdir expects a PDF file: {pdf_path}")
    return parse_document_to_workdir(
        pdf_path,
        output_base,
        config=config,
        on_output=on_output,
    )


def local_cli_probe(configured_path: str = "") -> dict[str, Any]:
    """Fast (no-subprocess) check for a local MinerU CLI.

    ``configured_path`` (the ``local_cli_path`` setting) takes precedence over
    PATH lookup so MinerU can live in an isolated env (uv tool / pipx /
    separate conda) without PATH games. Returns ``{found, command, path,
    source}`` where ``source`` is ``"configured"`` or ``"path"``. Cheap enough
    for CLI discovery; readiness and parsing also check the cached version.
    """
    configured = (configured_path or "").strip()
    if configured:
        candidate = Path(configured).expanduser()
        found = candidate.is_file() and os.access(candidate, os.X_OK)
        return {
            "found": found,
            "command": candidate.name,
            "path": str(candidate),
            "source": "configured",
        }
    for command in _LOCAL_CLI_COMMANDS:
        path = shutil.which(command)
        if path:
            return {"found": True, "command": command, "path": path, "source": "path"}
    return {"found": False, "command": "", "path": "", "source": "path"}


def local_cli_version(command: str, timeout: float = 60.0) -> str:
    """Run ``<command> --version`` and return the first output line ("" on any
    failure). ``command`` must be a whitelisted name or an existing executable
    path (the validated ``local_cli_path``) — anything else is refused."""
    if command not in _LOCAL_CLI_COMMANDS:
        candidate = Path(command).expanduser()
        if not (candidate.is_file() and os.access(candidate, os.X_OK)):
            return ""
        command = str(candidate)
    try:
        result = subprocess.run(  # nosec B603 — whitelisted name or validated executable
            [command, "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
            **no_window_kwargs(),
        )
    except Exception:
        return ""
    if result.returncode != 0:
        return ""
    output = (result.stdout or result.stderr or "").strip()
    # Some installations print startup notices before Click's version line.
    for line in output.splitlines():
        if _VERSION_LINE.fullmatch(line.strip()):
            return line.strip()[:120]
    return output.splitlines()[0][:120] if output else ""


_VERSION_LINE = re.compile(
    r"(?:mineru(?:\.exe)?(?:,\s*|\s+)version\s*:?\s*)?v?(\d+)\.\d+(?:\.\d+)?[a-z0-9.+-]*",
    re.IGNORECASE,
)
# Public OCR language keys and aliases supported by the MinerU 3.4.5 CLI.
_OCR_LANGUAGES = frozenset(
    "ch ch_server korean ta te ka th el arabic east_slavic cyrillic devanagari".split()
)
_OCR_ALIASES = {
    "zh": "ch",
    "zh_cn": "ch",
    "zh_tw": "ch",
    "en": "ch",
    "ja": "ch",
    "japan": "ch",
    "chinese_cht": "ch",
    "latin": "ch",
    "ko": "korean",
}


@lru_cache(maxsize=8)
def _cached_cli_version(command: str, modified_ns: int) -> str:
    """Avoid importing the external CLI for every document in a batch."""
    version = local_cli_version(command)
    if not _VERSION_LINE.fullmatch(version):
        # Do not cache transient startup failures.
        raise ValueError("unrecognized MinerU version")
    return version


def local_cli_compatibility(command: str) -> tuple[str, tuple[str, ...], str]:
    """Version, selectable backends, and any non-blocking version warning."""
    version = ""
    if Path(command).name.lower() not in {"magic-pdf", "magic-pdf.exe"}:
        try:
            version = _cached_cli_version(command, Path(command).stat().st_mtime_ns)
        except (OSError, ValueError):
            pass
    if mineru_version_is_current(version):
        return version, MINERU_LOCAL_BACKENDS, ""
    match = _VERSION_LINE.fullmatch(version)
    # Older 3.x CLIs accepted pipeline flags; other legacy CLIs keep their
    # original no-argument default, which is the Hybrid backend.
    backends = (
        ("pipeline", MINERU_DEFAULT_LOCAL_BACKEND)
        if match and match.group(1) == "3"
        else (MINERU_DEFAULT_LOCAL_BACKEND,)
    )
    return version, backends, unsupported_mineru_version_message(version)


def check_local_cli_version(command: str, *, model_version: str) -> str:
    """Reject only choices the installed CLI cannot honor."""
    backend = canonical_mineru_backend("local", model_version)
    version, supported, _warning = local_cli_compatibility(command)
    # Older saved installations used "pipeline" as the default while the
    # CLI ran without flags. Preserve that operation on legacy/unknown CLIs
    # without advertising an explicit backend switch they cannot perform.
    if backend == "pipeline" and supported == (MINERU_DEFAULT_LOCAL_BACKEND,):
        return version
    if backend not in supported:
        raise MinerUError(
            f"Local MinerU CLI {version or 'with an unknown version'} does not support "
            f"the selected backend {backend}. Supported backends: {', '.join(supported)}.",
            code="unsupported_backend",
        )
    return version


def _local_parse_options(command: str | None, config: MinerUConfig) -> list[str]:
    if not command:
        return []
    version = check_local_cli_version(command, model_version=config.model_version)
    backend = canonical_mineru_backend("local", config.model_version)
    version_match = _VERSION_LINE.fullmatch(version)
    legacy_default = backend == MINERU_DEFAULT_LOCAL_BACKEND or (
        backend == "pipeline" and not (version_match and version_match.group(1) == "3")
    )
    if not mineru_version_is_current(version) and legacy_default:
        if (
            not config.enable_formula
            or not config.enable_table
            or config.is_ocr
            or config.language.strip().lower() != "auto"
        ):
            raise MinerUError(
                "This MinerU CLI cannot apply the selected parsing options with its "
                "legacy default backend. Update MinerU or restore the default options.",
                code="unsupported_parse_options",
            )
        return []
    options = [
        "-b",
        backend,
        "-f",
        str(config.enable_formula).lower(),
        "-t",
        str(config.enable_table).lower(),
    ]
    if backend != "vlm-engine":
        options.extend(["-m", "ocr" if config.is_ocr else "auto"])
    if backend == "pipeline":
        lang = config.language.strip().lower().replace("-", "_")
        if lang and lang != "auto":
            key = _OCR_ALIASES.get(lang, lang)
            if key not in _OCR_LANGUAGES:
                raise MinerUError(
                    f"Unsupported local MinerU OCR language {config.language!r}. "
                    "Select auto or a supported pipeline language.",
                    code="unsupported_ocr_language",
                )
            options.extend(["-l", key])
    return options


def _parse_local(
    source_path: Path,
    output_base: Path,
    *,
    config: MinerUConfig,
    on_output: Callable[[str], None] | None = None,
) -> Path:
    """Local-CLI branch: delegate to the existing subprocess parser and return
    the deterministic output directory it writes to (``<base>/<stem>``)."""
    from .models import model_env_overrides, render_env_overrides

    cli_command = None
    if (config.local_cli_path or "").strip():
        probe = local_cli_probe(config.local_cli_path)
        if not probe["found"]:
            raise MinerUError(
                f"Configured MinerU CLI path is not an executable file: {probe['path']}. "
                "Fix it in Settings → MinerU (or clear it to auto-detect from PATH).",
                code=str(LocalParseReason.CLI_MISSING),
            )
        cli_command = probe["path"]
    else:
        probe = local_cli_probe()
        if probe["found"]:
            cli_command = probe["path"]

    if (
        cli_command
        and Path(cli_command).name == "magic-pdf"
        and source_path.suffix.lower() != ".pdf"
    ):
        raise MinerUError(
            "The legacy magic-pdf CLI only accepts PDF files. Install the current "
            f"MinerU CLI (`{MINERU_INSTALL_COMMAND}`) to parse images, "
            "DOCX, PPTX, or XLSX.",
            code=str(LocalParseReason.LEGACY_CLI_INPUT),
        )

    # A lazy first-parse model download must honor the configured source and
    # custom address, not just the explicit Download button.
    download_env = model_env_overrides(config.model_download_source, config.model_download_endpoint)
    # Only the local CLI renders pages in this process tree; cloud mode never
    # does, so the Windows render-thread guard belongs on this branch alone.
    subprocess_env = {**download_env, **render_env_overrides()}
    logger.info("Parsing %s via local MinerU CLI (%s)", source_path.name, cli_command or "PATH")
    result = parse_document_with_mineru_result(
        str(source_path),
        str(output_base),
        on_output=on_output,
        cli_command=cli_command,
        extra_env=subprocess_env,
        parse_options=_local_parse_options(cli_command, config),
    )
    if not result.ok:
        reason = result.reason or LocalParseReason.EXCEPTION
        message = _LOCAL_FAILURE_MESSAGES[reason].format(detail=result.detail or "no output")
        if reason in {
            LocalParseReason.NONZERO_EXIT,
            LocalParseReason.NO_ARTIFACTS,
            LocalParseReason.EXCEPTION,
            LocalParseReason.CLEANUP_FAILED,
        }:
            message += (
                " Retry restarts this document from the beginning; completed compatible "
                "document parses will be reused. Incomplete output is retained for diagnosis."
            )
        raise MinerUError(
            message,
            code=str(reason),
            detail=result.detail,
        )
    working_dir = output_base / source_path.stem
    if not working_dir.is_dir():
        # Defensive: the CLI names its output dir after the source stem, but fall
        # back to the newest sub-directory if that assumption ever breaks.
        subdirs = sorted(
            (d for d in output_base.iterdir() if d.is_dir()),
            key=lambda d: d.stat().st_mtime,
            reverse=True,
        )
        if not subdirs:
            raise MinerUError("MinerU produced no output directory.")
        working_dir = subdirs[0]
    return working_dir


__all__ = [
    "MinerUError",
    "check_local_cli_version",
    "local_cli_probe",
    "local_cli_version",
    "parse_document_to_workdir",
    "parse_pdf_to_workdir",
]
