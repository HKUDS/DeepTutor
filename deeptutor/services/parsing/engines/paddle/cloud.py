"""PaddleOCR AI Studio cloud API backend (飞桨云端).

Implements the same REST protocol the official ``paddleocr`` package's API
client and the ``paddleocr-mcp`` server use:

1. ``POST /api/v2/ocr/jobs`` with a multipart form (``model``,
   ``optionalPayload`` as a JSON string, ``file``) → ``{code: 0, data: {jobId}}``
2. Poll ``GET /api/v2/ocr/jobs/{jobId}`` until ``state`` is ``done``/``failed``
   (``pending``/``running`` intermediate states)
3. On ``done``, fetch ``resultUrl.jsonUrl`` (a pre-signed object-storage link)
   → JSONL, one line per page:
   ``{"result": {"layoutParsingResults": [{"markdown": {"text": ..., "images": {...}}}]}}``
4. Assemble the page markdown into ``<stem>.md`` and download referenced images
   into ``images/`` so the workdir matches the shared cache contract.

The module is synchronous on purpose — it runs inside the worker thread the
ParseService spawns, so a blocking ``httpx.Client`` is the simplest correct
choice (no nested event loop).

Model ids (document parsing): ``PaddleOCR-VL``, ``PaddleOCR-VL-1.5``,
``PaddleOCR-VL-1.6``, ``PP-StructureV3``.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import re
import time
from typing import Callable, Optional
from urllib.parse import quote, urlsplit

import httpx

from .config import PaddleConfig, PaddleError

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://paddleocr.aistudio-app.com"
JOBS_PATH = "/api/v2/ocr/jobs"

# Polling defaults (mirror the paddleocr package's async poller).
DEFAULT_POLL_INTERVAL_SECONDS = 2.0
_POLL_MULTIPLIER = 1.5
_POLL_MAX_INTERVAL_SECONDS = 10.0
_MAX_RESULT_BYTES = 32 * 1024 * 1024
_MAX_IMAGE_BYTES = 16 * 1024 * 1024
_MAX_TOTAL_IMAGE_BYTES = 128 * 1024 * 1024

_TERMINAL_DONE = "done"
_TERMINAL_FAIL = "failed"

# Block-style markdown that only names an image without an inline path.
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")


def _snake_to_camel(name: str) -> str:
    """``use_layout_detection`` → ``useLayoutDetection``."""
    first, *rest = name.split("_")
    return first + "".join(part.capitalize() for part in rest)


def parse_cloud(
    source_path: Path,
    workdir: Path,
    config: PaddleConfig,
    *,
    on_progress: Optional[Callable[[str], None]] = None,
) -> Path:
    """Parse ``source_path`` (PDF or image) via PaddleOCR cloud; return workdir.

    Writes ``<stem>.md`` and ``images/`` directly into ``workdir`` (the cache
    signature dir) so ParseService's ``load_ir`` picks them up. Raises
    :class:`PaddleError` on any misconfiguration, API error, or timeout.
    """
    if not config.api_keys:
        raise PaddleError(
            "PaddleOCR cloud mode is selected but no API token is configured. "
            "Add your AI Studio access token in Settings → Document Parsing → PaddleOCR."
        )
    source_path = Path(source_path)
    if not source_path.is_file():
        raise PaddleError(f"File not found: {source_path}")

    def report(message: str) -> None:
        if on_progress is None:
            return
        try:
            on_progress(message)
        except Exception:
            logger.debug("on_progress callback failed", exc_info=True)

    base_url = config.base_url.rstrip("/") or DEFAULT_BASE_URL
    jobs_url = f"{base_url}{JOBS_PATH}"
    headers = {
        "Authorization": f"Bearer {config.api_keys[0]}",
        "Accept": "application/json",
    }

    report(f"PaddleOCR: submitting {source_path.name} ({source_path.stat().st_size / 1024:.0f} KB)")
    job_id = _submit(jobs_url, source_path, config, headers)
    report(f"PaddleOCR: job {job_id} submitted, polling…")

    jsonl_data = _poll_until_done(jobs_url, job_id, config, headers, report=report)
    report("PaddleOCR: downloading result")
    workdir.mkdir(parents=True, exist_ok=True)
    text = _render_markdown(jsonl_data, workdir, config)
    (workdir / f"{source_path.stem}.md").write_text(text, encoding="utf-8")
    logger.info("PaddleOCR cloud parse complete: %s → %s", source_path.name, workdir)
    return workdir


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def _submit(jobs_url: str, source_path: Path, config: PaddleConfig, headers: dict) -> str:
    """POST the file as multipart form; return the job id."""
    optional_payload = json.dumps(
        {_snake_to_camel(k): v for k, v in config.optional_payload().items()}
    )
    data = {
        "model": config.model,
        "optionalPayload": optional_payload,
    }
    try:
        with open(source_path, "rb") as handle:
            response = httpx.post(
                jobs_url,
                headers=headers,
                data=data,
                files={"file": (source_path.name, handle)},
                timeout=config.request_timeout,
            )
    except httpx.HTTPError as exc:
        raise PaddleError(f"Failed to submit file to PaddleOCR: {exc}") from exc
    payload = _unwrap(response)
    job_id = (payload.get("data") or {}).get("jobId")
    if not isinstance(job_id, str) or not job_id:
        raise PaddleError("PaddleOCR API did not return a jobId.")
    return job_id


def _poll_until_done(
    jobs_url: str,
    job_id: str,
    config: PaddleConfig,
    headers: dict,
    *,
    report: Optional[Callable[[str], None]] = None,
) -> list[dict]:
    """Poll the job status until ``done``; return the parsed JSONL rows."""
    deadline = time.monotonic() + config.poll_timeout
    interval = DEFAULT_POLL_INTERVAL_SECONDS
    last_state = ""
    last_report = ""
    while True:
        try:
            response = httpx.get(
                f"{jobs_url}/{quote(job_id, safe='')}",
                headers=headers,
                timeout=config.request_timeout,
            )
        except httpx.HTTPError as exc:
            raise PaddleError(f"PaddleOCR status poll failed: {exc}") from exc
        payload = _unwrap(response)
        data = payload.get("data") or {}
        state = str(data.get("state") or "").strip().lower()
        if state not in ("pending", "running", "done", "failed"):
            raise PaddleError(f"PaddleOCR returned unknown job state: {state!r}")
        last_state = state or last_state
        if state == _TERMINAL_DONE:
            result_url = data.get("resultUrl") or {}
            json_url = str(result_url.get("jsonUrl") or "").strip()
            if not json_url:
                raise PaddleError("PaddleOCR reported done but returned no resultUrl.jsonUrl.")
            return _fetch_jsonl(json_url, config)
        if state == _TERMINAL_FAIL:
            error_msg = str(data.get("errorMsg") or "unknown error")
            raise PaddleError(f"PaddleOCR failed to parse the document: {error_msg}")
        if report is not None:
            progress = data.get("progress") or {}
            done_pages = progress.get("extractedPages") if isinstance(progress, dict) else None
            total_pages = progress.get("totalPages") if isinstance(progress, dict) else None
            text = f"PaddleOCR: {state}"
            if done_pages is not None and total_pages:
                text += f" ({done_pages}/{total_pages} pages)"
            if text != last_report:
                last_report = text
                try:
                    report(text)
                except Exception:
                    report = None
        if time.monotonic() >= deadline:
            raise PaddleError(
                f"PaddleOCR parsing timed out after {int(config.poll_timeout)}s "
                f"(last state: {last_state or 'unknown'})."
            )
        time.sleep(min(interval, max(0.5, deadline - time.monotonic())))
        interval = min(interval * _POLL_MULTIPLIER, _POLL_MAX_INTERVAL_SECONDS)


def _download(url: str, config: PaddleConfig, limit: int) -> bytes:
    # Result and image links come from the remote parse. Do not forward the
    # token or follow redirects; accept the configured service and Baidu BOS.
    target = urlsplit(url)
    host = target.hostname or ""
    if (
        target.scheme != "https"
        or target.username
        or target.password
        or target.port not in (443, None)
        or (host != urlsplit(config.base_url).hostname and not host.endswith(".bcebos.com"))
    ):
        raise PaddleError("Unexpected PaddleOCR artifact host.")
    data = bytearray()
    try:
        with httpx.stream(
            "GET", url, follow_redirects=False, timeout=config.request_timeout
        ) as response:
            if response.status_code != 200:
                raise PaddleError(f"PaddleOCR artifact returned HTTP {response.status_code}.")
            for chunk in response.iter_bytes(64 * 1024):
                if len(data) + len(chunk) > limit:
                    raise PaddleError("PaddleOCR artifact exceeded the download limit.")
                data.extend(chunk)
    except httpx.HTTPError:
        raise PaddleError("PaddleOCR artifact download failed.") from None
    return bytes(data)


def _fetch_jsonl(url, config):
    try:
        rows = [
            json.loads(line)
            for line in _download(url, config, _MAX_RESULT_BYTES).splitlines()
            if line.strip()
        ]
        if not all(isinstance(row, dict) for row in rows):
            raise ValueError
        return rows
    except (ValueError, UnicodeError) as exc:
        raise PaddleError("Invalid PaddleOCR result JSONL.") from exc


def _render_markdown(rows, workdir, config):
    parts = []
    saved = {}
    remaining = _MAX_TOTAL_IMAGE_BYTES
    for row in rows:
        for item in (row.get("result") or {}).get("layoutParsingResults") or []:
            markdown = item.get("markdown") or {}
            text = str(markdown.get("text") or "").strip()
            replacements = {}
            for name, url in (markdown.get("images") or {}).items():
                if not config.write_images:
                    replacements[name] = ""
                    continue
                if url not in saved:
                    if len(saved) >= 512:
                        raise PaddleError("Too many PaddleOCR images in one document.")
                    content = _download(url, config, min(remaining, _MAX_IMAGE_BYTES))
                    from io import BytesIO

                    from PIL import Image

                    with Image.open(BytesIO(content)) as img:
                        extension = {
                            "PNG": "png",
                            "JPEG": "jpg",
                            "WEBP": "webp",
                            "GIF": "gif",
                            "BMP": "bmp",
                        }.get(img.format)
                        if not extension or img.width * img.height > 64_000_000:
                            raise PaddleError("Invalid PaddleOCR image.")
                        img.verify()
                    remaining -= len(content)
                    local = f"images/img_{len(saved) + 1:03d}.{extension}"
                    (workdir / "images").mkdir(exist_ok=True)
                    (workdir / local).write_bytes(content)
                    saved[url] = local
                replacements[name] = saved[url]
            if text:

                def replace_image(match):
                    original = match.group(1)
                    if original not in replacements:
                        return match.group(0)
                    local = replacements[original]
                    return (
                        match.group(0).replace("(" + original + ")", "(" + local + ")")
                        if local
                        else ""
                    )

                parts.append(_IMAGE_RE.sub(replace_image, text))
            else:
                parts.extend(f"![img]({local})" for local in replacements.values() if local)
    if not any(part.strip() for part in parts):
        raise PaddleError("PaddleOCR returned no document content.")
    return "\n\n".join(parts)


def _unwrap(response: httpx.Response) -> dict:
    """Validate HTTP + business code; return the full payload dict."""
    if response.status_code == 401:
        raise PaddleError(
            "PaddleOCR rejected the token (401). Check the AI Studio access token "
            "in Settings → Document Parsing → PaddleOCR."
        )
    if response.status_code == 429:
        raise PaddleError(
            "PaddleOCR rate limit hit (429). Try again later or reduce request volume."
        )
    if response.status_code >= 400:
        raise PaddleError(
            f"PaddleOCR API returned HTTP {response.status_code}: {response.text[:300]}"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise PaddleError(f"PaddleOCR returned a non-JSON response: {exc}") from exc
    code = payload.get("code")
    if code not in (0, None):
        message = str(payload.get("message") or payload.get("msg") or "unknown error")
        raise PaddleError(f"PaddleOCR API error (code {code}): {message}")
    return payload
