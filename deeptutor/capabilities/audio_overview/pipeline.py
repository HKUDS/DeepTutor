"""Grounded two-voice audio overview generation pipeline."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
import io
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any, TypeVar
import wave

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from deeptutor.capabilities.audio_overview.request_config import AudioOverviewRequestConfig
from deeptutor.utils.json_parser import parse_json_response
from deeptutor.utils.process import no_window_kwargs


class AudioOverviewError(ValueError):
    """A user-readable failure in one of the deterministic pipeline gates."""


class ScriptSegment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    speaker: str
    text: str = Field(min_length=1, max_length=4_000)
    source_ids: list[str] = Field(default_factory=list)


class AudioOverviewScript(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=1, max_length=200)
    segments: list[ScriptSegment] = Field(min_length=2, max_length=80)

    @model_validator(mode="after")
    def _validate_alternating_roles(self) -> AudioOverviewScript:
        for index, segment in enumerate(self.segments):
            expected = "host" if index % 2 == 0 else "expert"
            if segment.speaker != expected:
                raise ValueError(
                    f"segment {index + 1} must be spoken by {expected}, "
                    f"not {segment.speaker or 'unknown'}"
                )
            segment.source_ids = list(dict.fromkeys(segment.source_ids))
        return self


@dataclass(frozen=True, slots=True)
class SourceCitation:
    source_id: str
    title: str
    locator: str
    snippet: str

    def reference_dict(self) -> dict[str, str]:
        return {
            "source_id": self.source_id,
            "title": self.title,
            "locator": self.locator,
        }


@dataclass(frozen=True, slots=True)
class RetrievedContext:
    answer: str
    citations: list[SourceCitation]

    @property
    def citation_ids(self) -> set[str]:
        return {citation.source_id for citation in self.citations}


@dataclass(frozen=True, slots=True)
class AudioOverviewArtifacts:
    title: str
    script: AudioOverviewScript
    transcript: str
    audio_path: Path
    transcript_path: Path
    citations: list[dict[str, str]]
    workspace_items: list[dict[str, Any]]


RagSearchFunc = Callable[..., Awaitable[dict[str, Any]]]
CompleteFunc = Callable[[str, str], Awaitable[str]]
SpeechFunc = Callable[..., Awaitable[tuple[bytes, str]]]

_MAX_QUERY_CHARS = 1_000
_MAX_SNIPPET_CHARS = 2_000
_MAX_CONTEXT_CHARS = 16_000
_MAX_TTS_CONCURRENCY = 4
_MAX_FFMPEG_CONCURRENCY = 4
_FFMPEG_DECODE_TIMEOUT_SECONDS = 60.0
_FFMPEG_ENCODE_TIMEOUT_SECONDS = 180.0
_FFMPEG_CLEANUP_GRACE_SECONDS = 5.0
_SOURCE_FIELDS = ("sources", "citations", "search_results", "documents")
_TITLE_FIELDS = ("title", "source", "filename", "file_name", "document", "document_name", "path")
_LOCATOR_FIELDS = ("locator", "page", "page_number", "section", "url", "source_url")
_SNIPPET_FIELDS = ("snippet", "content", "text", "preview", "excerpt")

_ItemT = TypeVar("_ItemT")
_ResultT = TypeVar("_ResultT")


async def _drain_tasks(
    tasks: Sequence[asyncio.Task[Any]],
    *,
    timeout: float | None = None,
) -> bool:
    """Wait for tasks to finish without re-cancelling them.

    Returns ``True`` if the caller received ``CancelledError`` while waiting.
    """
    cancelled = False
    pending = [task for task in tasks if not task.done()]
    if pending:
        drain = asyncio.gather(*pending, return_exceptions=True)
        deadline = None if timeout is None else asyncio.get_running_loop().time() + timeout
        while not drain.done():
            try:
                if deadline is None:
                    await asyncio.shield(drain)
                else:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        break
                    async with asyncio.timeout(remaining):
                        await asyncio.shield(drain)
            except asyncio.CancelledError:
                cancelled = True
            except TimeoutError:
                break
    for task in tasks:
        if task.done() and not task.cancelled():
            task.exception()
    return cancelled


async def _gather_bounded(
    items: Sequence[_ItemT],
    worker: Callable[[_ItemT], Awaitable[_ResultT]],
    *,
    max_concurrency: int,
) -> list[_ResultT]:
    """Run ``worker`` over ``items`` with bounded concurrency, preserving order.

    Fails fast on worker errors or cancellation without ``ExceptionGroup`` wrapping,
    skipping queued items and draining in-flight siblings before returning.
    """
    if not items:
        return []
    semaphore = asyncio.Semaphore(max(1, max_concurrency))
    aborted = False

    async def _run_one(item: _ItemT) -> _ResultT:
        nonlocal aborted
        async with semaphore:
            if aborted:
                raise asyncio.CancelledError
            try:
                return await worker(item)
            except BaseException:
                aborted = True
                raise

    tasks = [asyncio.create_task(_run_one(item)) for item in items]
    pending: set[asyncio.Task[_ResultT]] = set(tasks)
    originating_error: BaseException | None = None
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            failed = [
                task
                for task in tasks
                if task in done and (task.cancelled() or task.exception() is not None)
            ]
            if failed:
                originating_error = next(
                    (task.exception() for task in failed if not task.cancelled()),
                    asyncio.CancelledError(),
                )
                break
    except BaseException as exc:
        originating_error = exc

    if originating_error is not None:
        aborted = True
        for task in tasks:
            if not task.done():
                task.cancel()
        cancelled_during_drain = await _drain_tasks(tasks)
        if cancelled_during_drain and not isinstance(originating_error, asyncio.CancelledError):
            raise asyncio.CancelledError from None
        raise originating_error

    return [task.result() for task in tasks]


async def _await_to_thread(func: Callable[[], _ResultT]) -> _ResultT:
    """Run a short blocking file helper off the event loop and wait for close on cancel."""
    task = asyncio.create_task(asyncio.to_thread(func))
    try:
        return await asyncio.shield(task)
    except BaseException as exc:
        cancelled = await _drain_tasks([task])
        if cancelled and not isinstance(exc, asyncio.CancelledError):
            raise asyncio.CancelledError from None
        raise


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _create_staging_path(output_dir: Path, stem: str, suffix: str) -> Path:
    fd, raw_path = tempfile.mkstemp(dir=output_dir, prefix=f".{stem}-", suffix=suffix)
    os.close(fd)
    return Path(raw_path)


def _wave_parameters(audio: bytes) -> tuple[int, int, int] | None:
    try:
        with wave.open(io.BytesIO(audio), "rb") as source:
            return source.getnchannels(), source.getsampwidth(), source.getframerate()
    except (EOFError, wave.Error):
        return None


def _matching_wav_params(parts: list[tuple[bytes, str]]) -> tuple[int, int, int] | None:
    wave_params = [_wave_parameters(audio) for audio, _ in parts]
    first_params = wave_params[0]
    if first_params is None or any(params != first_params for params in wave_params):
        return None
    return first_params


def _write_staged_wav(
    parts: list[tuple[bytes, str]],
    params: tuple[int, int, int],
    staged_output: Path,
) -> int:
    channels, sample_width, sample_rate = params
    total_frames = 0
    with wave.open(str(staged_output), "wb") as target:
        target.setnchannels(channels)
        target.setsampwidth(sample_width)
        target.setframerate(sample_rate)
        for audio, _ in parts:
            with wave.open(io.BytesIO(audio), "rb") as source:
                frame_count = source.getnframes()
                target.writeframes(source.readframes(frame_count))
                total_frames += frame_count
    return total_frames


async def _terminate_process(
    proc: asyncio.subprocess.Process,
    comm_task: asyncio.Task[tuple[bytes, bytes]],
) -> bool:
    """Kill ``proc``, drain its pipes via ``comm_task``, and reap the child."""
    stdin = getattr(proc, "stdin", None)
    if stdin is not None and not stdin.is_closing():
        try:
            stdin.close()
        except Exception:
            pass
    if proc.returncode is None:
        try:
            proc.kill()
        except OSError:
            pass

    cancelled = await _drain_tasks([comm_task], timeout=_FFMPEG_CLEANUP_GRACE_SECONDS)
    if not comm_task.done():
        comm_task.cancel()
        if await _drain_tasks([comm_task]):
            cancelled = True
    if proc.returncode is None:
        wait_task = asyncio.create_task(proc.wait())
        if await _drain_tasks([wait_task], timeout=_FFMPEG_CLEANUP_GRACE_SECONDS):
            cancelled = True
        if not wait_task.done():
            wait_task.cancel()
            if await _drain_tasks([wait_task]):
                cancelled = True
    return cancelled


def _run_ffmpeg_sync(
    argv: list[str],
    *,
    stdin_data: bytes | None,
    timeout: float,
    capture_stdout: bool,
) -> tuple[int, bytes, bytes]:
    """Thread fallback for loops without async subprocess support (e.g. Windows Selector)."""
    try:
        completed = subprocess.run(  # nosec B607 - fixed ffmpeg argv, no shell
            argv,
            input=stdin_data,
            stdin=None if stdin_data is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
            **no_window_kwargs(),
        )
    except FileNotFoundError as exc:
        raise AudioOverviewError("ffmpeg is required to join this speech format.") from exc
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("ffmpeg timed out") from exc
    return completed.returncode, completed.stdout or b"", completed.stderr or b""


async def _run_ffmpeg(
    args: list[str],
    *,
    stdin_data: bytes | None = None,
    timeout: float,
    capture_stdout: bool = True,
) -> tuple[int, bytes, bytes]:
    argv = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", *args]
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE if capture_stdout else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            **no_window_kwargs(),
        )  # nosec B603 - fixed ffmpeg binary and argv, no shell
    except FileNotFoundError as exc:
        raise AudioOverviewError("ffmpeg is required to join this speech format.") from exc
    except NotImplementedError:
        return await _await_to_thread(
            lambda: _run_ffmpeg_sync(
                argv,
                stdin_data=stdin_data,
                timeout=timeout,
                capture_stdout=capture_stdout,
            )
        )

    comm_task = asyncio.create_task(proc.communicate(stdin_data))
    try:
        async with asyncio.timeout(timeout):
            out, err = await asyncio.shield(comm_task)
    except BaseException as exc:
        cancelled_during_cleanup = await _terminate_process(proc, comm_task)
        if cancelled_during_cleanup and not isinstance(exc, asyncio.CancelledError):
            raise asyncio.CancelledError from None
        raise

    returncode = proc.returncode if proc.returncode is not None else -1
    return returncode, out or b"", err or b""


async def _render_audio_async(parts: list[tuple[bytes, str]], output_dir: Path, stem: str) -> Path:
    """Join decoded audio frames asynchronously with bounded concurrency and cancellation."""
    if not parts or any(not audio for audio, _ in parts):
        raise AudioOverviewError("The speech provider returned empty audio.")

    wav_params = _matching_wav_params(parts)
    if wav_params is not None:
        output = output_dir / f"{stem}.wav"
        staged_output = _create_staging_path(output_dir, stem, ".tmp.wav")
        try:
            total_frames = await _await_to_thread(
                lambda: _write_staged_wav(parts, wav_params, staged_output)
            )
            if (
                total_frames <= 0
                or not staged_output.is_file()
                or staged_output.stat().st_size == 0
            ):
                raise AudioOverviewError("The speech provider returned empty audio.")
            os.replace(staged_output, output)
            return output
        except BaseException:
            _safe_unlink(staged_output)
            raise

    from deeptutor.services.voice.audio import _parse_pcm_content_type

    async def _decode_part(part: tuple[bytes, str]) -> bytes:
        audio, content_type = part
        input_args: list[str] = []
        pcm = _parse_pcm_content_type(content_type)
        if pcm is not None:
            sample_rate, channels = pcm
            input_args = ["-f", "s16le", "-ar", str(sample_rate), "-ac", str(channels)]
        try:
            returncode, stdout, _ = await _run_ffmpeg(
                [*input_args, "-i", "pipe:0", "-f", "s16le", "-ar", "24000", "-ac", "1", "pipe:1"],
                stdin_data=audio,
                timeout=_FFMPEG_DECODE_TIMEOUT_SECONDS,
                capture_stdout=True,
            )
        except TimeoutError as exc:
            raise AudioOverviewError("Timed out while decoding audio overview segments.") from exc
        if returncode != 0 or not stdout:
            raise AudioOverviewError(
                "The speech provider returned audio that could not be decoded."
            )
        return stdout

    output = output_dir / f"{stem}.mp3"
    with tempfile.TemporaryDirectory(
        prefix="audio-overview-", ignore_cleanup_errors=True
    ) as directory:
        raw_path = Path(directory) / "joined.pcm"
        for start in range(0, len(parts), _MAX_FFMPEG_CONCURRENCY):
            batch = parts[start : start + _MAX_FFMPEG_CONCURRENCY]
            decoded_batch = await _gather_bounded(
                batch,
                _decode_part,
                max_concurrency=_MAX_FFMPEG_CONCURRENCY,
            )

            def _append_batch() -> None:
                with raw_path.open("ab") as raw:
                    raw.writelines(decoded_batch)

            await _await_to_thread(_append_batch)
            decoded_batch.clear()

        staged_output = _create_staging_path(output_dir, stem, ".tmp.mp3")
        try:
            try:
                returncode, _, _ = await _run_ffmpeg(
                    [
                        "-f",
                        "s16le",
                        "-ar",
                        "24000",
                        "-ac",
                        "1",
                        "-i",
                        str(raw_path),
                        "-codec:a",
                        "libmp3lame",
                        "-q:a",
                        "4",
                        "-f",
                        "mp3",
                        "-y",
                        str(staged_output),
                    ],
                    stdin_data=None,
                    timeout=_FFMPEG_ENCODE_TIMEOUT_SECONDS,
                    capture_stdout=False,
                )
            except TimeoutError as exc:
                raise AudioOverviewError("Timed out while encoding the audio overview.") from exc
            if returncode != 0 or not staged_output.is_file() or staged_output.stat().st_size == 0:
                raise AudioOverviewError("Could not encode the audio overview.")
            os.replace(staged_output, output)
        except BaseException:
            _safe_unlink(staged_output)
            raise
    return output


def _render_audio(parts: list[tuple[bytes, str]], output_dir: Path, stem: str) -> Path:
    """Synchronous wrapper for non-async callers (not valid inside a running event loop)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_render_audio_async(parts, output_dir, stem))
    raise RuntimeError(
        "_render_audio() cannot be called from a running event loop; "
        "await _render_audio_async() instead."
    )


def parse_script(raw_response: str, citation_ids: set[str]) -> AudioOverviewScript:
    """Parse and strictly validate the LLM script without repairing citations."""

    payload = parse_json_response(raw_response, fallback=None)
    if not isinstance(payload, dict):
        raise AudioOverviewError("The audio overview model did not return a JSON object.")
    try:
        script = AudioOverviewScript.model_validate(payload)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise AudioOverviewError(f"Invalid audio overview script: {details}") from exc

    for index, segment in enumerate(script.segments, start=1):
        unknown = sorted(set(segment.source_ids) - citation_ids)
        if unknown:
            raise AudioOverviewError(f"Invalid citation in segment {index}: {', '.join(unknown)}.")
    return script


def _first_text(row: Mapping[str, Any], fields: tuple[str, ...]) -> str:
    for field in fields:
        value = row.get(field)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _citation_title(row: Mapping[str, Any], fallback: str) -> str:
    title = _first_text(row, _TITLE_FIELDS)
    if title and ("/" in title or "\\" in title) and not title.startswith("http"):
        title = Path(title).name
    return title[:200] or fallback


def _source_rows(result: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    for field in _SOURCE_FIELDS:
        value = result.get(field)
        if not isinstance(value, list):
            continue
        rows = [row for row in value if isinstance(row, Mapping)]
        if rows:
            return rows
    return []


def normalize_rag_result(result: Mapping[str, Any]) -> RetrievedContext:
    if result.get("error_type") or result.get("needs_reindex"):
        reason = str(
            result.get("answer") or result.get("content") or "the knowledge base is not searchable"
        )
        raise AudioOverviewError(f"RAG retrieval failed: {reason[:500]}")

    citations: list[SourceCitation] = []
    for index, row in enumerate(_source_rows(result), start=1):
        source_id = f"S{index}"
        snippet = _first_text(row, _SNIPPET_FIELDS)[:_MAX_SNIPPET_CHARS]
        citations.append(
            SourceCitation(
                source_id=source_id,
                title=_citation_title(row, source_id),
                locator=_first_text(row, _LOCATOR_FIELDS)[:200],
                snippet=snippet,
            )
        )

    answer = str(result.get("answer") or result.get("content") or "").strip()
    if not answer and not citations:
        raise AudioOverviewError("The knowledge base returned no usable content.")
    return RetrievedContext(answer=answer[:_MAX_CONTEXT_CHARS], citations=citations)


def _safe_stem(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-.")
    return (cleaned[:100] or fallback).lower()


def _transcript(script: AudioOverviewScript, citations: list[SourceCitation], language: str) -> str:
    labels = (
        {"host": "Host", "expert": "Expert"}
        if not language.startswith("zh")
        else {
            "host": "主持人",
            "expert": "专家",
        }
    )
    lines = [f"# {script.title}", ""]
    if citations:
        lines.extend(["## Sources", ""])
        lines.extend(
            f"- [{citation.source_id}] {citation.title}"
            + (f" — {citation.locator}" if citation.locator else "")
            for citation in citations
        )
        lines.append("")
    lines.append("## Transcript")
    lines.append("")
    for segment in script.segments:
        marker = " ".join(f"[{source_id}]" for source_id in segment.source_ids)
        suffix = f" {marker}" if marker else ""
        lines.append(f"### {labels[segment.speaker]}")
        lines.append("")
        lines.append(f"{segment.text}{suffix}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


class AudioOverviewPipeline:
    """Generate and publish one bounded, KB-grounded overview artifact set."""

    def __init__(
        self,
        *,
        language: str = "en",
        system_prompt: str,
        instruction_prompt: str,
        rag_search_func: RagSearchFunc | None = None,
        complete_func: CompleteFunc | None = None,
        speech_func: SpeechFunc | None = None,
        workspace_output_dir: str | Path | None = None,
        workspace_logical_dir: str = "",
        workspace_id: str = "",
    ) -> None:
        self.language = language
        self.system_prompt = system_prompt
        self.instruction_prompt = instruction_prompt
        self._rag_search_func = rag_search_func
        self._complete_func = complete_func
        self._speech_func = speech_func
        self.workspace_output_dir = (
            Path(workspace_output_dir).resolve() if workspace_output_dir else None
        )
        self.workspace_logical_dir = workspace_logical_dir.strip("/")
        self.workspace_id = workspace_id

    async def retrieve(
        self, *, topic: str, kb_name: str, request_config: AudioOverviewRequestConfig
    ) -> RetrievedContext:
        query = " ".join(part.strip() for part in (topic, "audio overview") if part)
        query = query[:_MAX_QUERY_CHARS]
        rag_search = self._rag_search_func
        if rag_search is None:
            from deeptutor.tools.rag_tool import rag_search as rag_search_impl

            rag_search = rag_search_impl
        result = await rag_search(
            query,
            kb_name,
            top_k=request_config.max_context_chunks,
        )
        return normalize_rag_result(result)

    async def generate_script(
        self,
        *,
        topic: str,
        context: RetrievedContext,
        request_config: AudioOverviewRequestConfig,
    ) -> AudioOverviewScript:
        complete = self._complete_func
        if complete is None:
            from deeptutor.services.llm import factory as llm_factory
            from deeptutor.services.llm.config import get_llm_config

            llm_config = get_llm_config()

            async def complete(prompt: str, system_prompt: str) -> str:
                return await llm_factory.complete_with_config(
                    llm_config,
                    prompt,
                    system_prompt=system_prompt,
                )

        citation_block = (
            "\n".join(
                f"- [{citation.source_id}] {citation.title}"
                + (f" ({citation.locator})" if citation.locator else "")
                + f"\n  {citation.snippet}"
                for citation in context.citations
            )
            or "- No source metadata was returned; rely only on the retrieved answer."
        )
        from deeptutor.services.prompt.language import append_language_directive, language_label

        prompt = (
            f"{self.instruction_prompt}\n\n"
            f"Language: {language_label(self.language)}\n"
            f"Topic: {topic}\n"
            f"Target duration: about {request_config.target_minutes} minutes\n"
            "Valid citation IDs:\n"
            f"{citation_block}\n\n"
            f"Retrieved context:\n{context.answer or '(no synthesized answer)'}"
        )
        raw = await complete(prompt, append_language_directive(self.system_prompt, self.language))
        return parse_script(raw, context.citation_ids)

    async def publish(
        self,
        *,
        turn_id: str,
        script: AudioOverviewScript,
        context: RetrievedContext,
        request_config: AudioOverviewRequestConfig,
    ) -> AudioOverviewArtifacts:
        if self.workspace_output_dir is None:
            raise AudioOverviewError("No writable runtime workspace is available.")

        speech = self._speech_func
        if speech is None:
            from deeptutor.services.voice import synthesize_speech as synthesize_speech_impl

            speech = synthesize_speech_impl

        host_voice = request_config.host_voice
        expert_voice = request_config.expert_voice
        if self._speech_func is None and (host_voice is None or expert_voice is None):
            from deeptutor.services.config.provider_runtime import resolve_tts_runtime_config
            from deeptutor.services.voice.options import voice_model_options

            tts = resolve_tts_runtime_config()
            choices = voice_model_options(tts.provider_name, "tts", tts.model).get("voices", [])
            host_voice = host_voice or tts.voice
            expert_voice = expert_voice or next(
                (str(item["id"]) for item in choices if str(item["id"]) != host_voice),
                None,
            )
            # Providers without live voice discovery report no choices, so the
            # catalog's own voices are the only way to pick a second speaker.
            expert_voice = expert_voice or (tts.expert_voice or None)
            host_voice = host_voice or (tts.expert_voice or None)
            if not host_voice or not expert_voice or host_voice == expert_voice:
                raise AudioOverviewError(
                    "Configure distinct host and expert voices for the active TTS model."
                )
        else:
            host_voice = host_voice or "host"
            expert_voice = expert_voice or "expert"

        async def _synthesize_segment(segment: ScriptSegment) -> tuple[bytes, str]:
            voice = host_voice if segment.speaker == "host" else expert_voice
            audio, content_type = await speech(
                segment.text,
                voice=voice,
                response_format="mp3",
            )
            if not audio:
                raise AudioOverviewError("The speech provider returned empty audio.")
            return audio, content_type

        audio_parts = await _gather_bounded(
            script.segments,
            _synthesize_segment,
            max_concurrency=_MAX_TTS_CONCURRENCY,
        )

        stem = _safe_stem(f"{turn_id}-audio-overview", "audio-overview")
        transcript_path = self.workspace_output_dir / f"{stem}.md"
        transcript = _transcript(script, context.citations, self.language)

        try:
            self.workspace_output_dir.mkdir(parents=True, exist_ok=True)
            audio_path = await _render_audio_async(audio_parts, self.workspace_output_dir, stem)
            transcript_path.write_text(transcript, encoding="utf-8")
        except OSError as exc:
            raise AudioOverviewError(f"Could not write audio overview artifacts: {exc}") from exc

        workspace_items = self._publish_workspace_items(
            audio_path,
            transcript_path,
            title=script.title,
        )
        return AudioOverviewArtifacts(
            title=script.title,
            script=script,
            transcript=transcript,
            audio_path=audio_path,
            transcript_path=transcript_path,
            citations=[citation.reference_dict() for citation in context.citations],
            workspace_items=workspace_items,
        )

    def _publish_workspace_items(
        self,
        audio_path: Path,
        transcript_path: Path,
        *,
        title: str,
    ) -> list[dict[str, Any]]:
        if not self.workspace_id or not self.workspace_logical_dir:
            return []
        from deeptutor.services.workspace import get_content_workspace_service

        service = get_content_workspace_service()
        binding = service.binding_by_id(self.workspace_id)
        logical = self.workspace_logical_dir
        rows = [
            {
                "path": f"{logical}/{audio_path.name}",
                "title": title,
                "caption": "Audio overview",
            },
            {
                "path": f"{logical}/{transcript_path.name}",
                "title": title,
                "caption": "Audio overview transcript",
            },
        ]
        items = service.publish(binding, rows)
        return [item.to_dict() for item in items]


__all__ = [
    "AudioOverviewArtifacts",
    "AudioOverviewError",
    "AudioOverviewPipeline",
    "AudioOverviewScript",
    "RetrievedContext",
    "SourceCitation",
    "normalize_rag_result",
    "parse_script",
]
