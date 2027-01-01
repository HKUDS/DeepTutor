"""ffmpeg's pipe output is UTF-8, whatever code page the parent uses.

On a legacy Windows code page (cp936 on zh-CN systems, cp1252 on Western ones)
a captured ``subprocess`` in text mode decodes the child's output with the ANSI
code page. ffmpeg always writes UTF-8, so an error message that echoes a
non-ASCII media path cannot be decoded: the reader thread raises and
``completed.stderr`` comes back ``None``, so ``_chunk_media_audio`` died with
``AttributeError`` instead of the intended ``ReadingError`` carrying ffmpeg's
diagnostic. On code pages that do manage a decode the message arrived as
mojibake instead.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from deeptutor.reading import ingestion as ingestion_module
from deeptutor.reading.models import ReadingError

# ``ingestion.subprocess`` is the stdlib module itself, so replacing its
# ``run`` attribute patches it everywhere; the shim below calls this one.
_REAL_RUN = subprocess.run

# A single CJK character right before the extension keeps an odd number of
# high bytes, so cp936 hits an illegal trail byte instead of merely garbling.
_CHILD = (
    "import sys\n"
    "sys.stderr.buffer.write("
    "b'C:/Users/xiaomi/\\xe9\\x9f\\xb3\\xe4\\xb9\\x90/\\xe6\\xb1\\x87.mp3: "
    "Invalid data found when processing input\\n')\n"
    "sys.exit(3)\n"
)


def _ffmpeg_stub_run(argv, **kwargs):
    """Swap argv for a stub that prints what ffmpeg prints, keep the kwargs.

    When the call site leaves ``encoding`` unset — which is what the legacy
    ANSI code page gives ``text=True`` on zh-CN Windows — decode with cp936 so
    the simulation is deterministic on every host, including UTF-8-mode CI
    runners and non-Windows development machines.
    """
    if kwargs.get("encoding") is None:
        kwargs = {**kwargs, "encoding": "cp936"}
    return _REAL_RUN([sys.executable, "-c", _CHILD], **kwargs)


@pytest.mark.asyncio
async def test_ffmpeg_failure_surfaces_as_reading_error_on_legacy_code_pages(
    monkeypatch, tmp_path
) -> None:
    """When ffmpeg cannot read an upload, the learner sees ffmpeg's diagnostic.

    ``deeptutor.reading.ingestion._chunk_media_audio`` converts a non-zero
    ffmpeg exit into ``ReadingError(completed.stderr.strip() ...)``. Before the
    fix the undecodable stderr killed the reader thread, ``stderr`` arrived as
    ``None``, and media ingestion failed with ``AttributeError: 'NoneType'
    object has no attribute 'strip'``, hiding the real cause.
    """
    monkeypatch.setattr(ingestion_module.subprocess, "run", _ffmpeg_stub_run)
    monkeypatch.setattr(
        ingestion_module.shutil,
        "which",
        lambda name: "ffmpeg" if name == "ffmpeg" else None,
    )

    with pytest.raises(ReadingError, match="Invalid data found"):
        await ingestion_module._chunk_media_audio(tmp_path / "media.mp3")


@pytest.mark.asyncio
async def test_ffprobe_decodes_utf8_diagnostics_on_legacy_code_pages(monkeypatch, tmp_path) -> None:
    """A diagnostic on stderr must not break the reader thread or lose a valid duration."""
    diagnostics = []

    def probe(argv, **kwargs):
        assert argv[0] == "ffprobe"
        kwargs.setdefault("encoding", "cp936")
        child = (
            "import sys; print('12.5'); sys.stderr.buffer.write(b'\\xe6\\xb1\\x87.mp3: \\xff\\n')"
        )
        result = _REAL_RUN([sys.executable, "-c", child], **kwargs)
        diagnostics.append(result.stderr)
        return result

    monkeypatch.setattr(
        ingestion_module.shutil, "which", lambda name: name if name == "ffprobe" else None
    )
    monkeypatch.setattr(ingestion_module.subprocess, "run", probe)

    assert await ingestion_module._probe_media(tmp_path / "汇.mp3") == (12.5, b"")
    assert diagnostics == ["汇.mp3: \ufffd\n"]
