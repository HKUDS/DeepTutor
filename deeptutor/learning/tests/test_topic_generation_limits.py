"""Mastery Path route generation reads its source caps from ``DEEPTUTOR_LIMITS__``.

The caps used to be module constants, so reading more than sixteen selected
sources into a route needed a code change (#2604). These tests pin both halves
of the promise: an unset namespace still produces today's exact truncation, and
an override changes what the prompt is built from rather than merely what the
settings object reports.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from deeptutor.config.settings import LimitsSettings
from deeptutor.learning import topic_generation
from deeptutor.learning.models import TopicSource, TopicSourceKind

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ENV_NAMESPACE = "DEEPTUTOR_LIMITS__TOPIC_GENERATION__"


def _sources(count: int, *, excerpt_len: int) -> list[TopicSource]:
    return [
        TopicSource(
            id=f"source-{index}",
            kind=TopicSourceKind.KNOWLEDGE_BASE,
            source_id=f"kb-{index}",
            label=f"Source {index}",
            excerpt="x" * excerpt_len,
            position=index,
        )
        for index in range(count)
    ]


def _apply_env(monkeypatch: pytest.MonkeyPatch, **overrides: int) -> None:
    """Rebuild the accessor the way process start would, from a clean namespace.

    ``topic_generation.limits`` is resolved once at import, so a test that wants
    a different environment has to re-instantiate it the way the module does.
    """
    for name in [key for key in os.environ if key.upper().startswith("DEEPTUTOR_LIMITS__")]:
        monkeypatch.delenv(name, raising=False)
    for field, value in overrides.items():
        monkeypatch.setenv(f"{_ENV_NAMESPACE}{field.upper()}", str(value))
    monkeypatch.setattr(topic_generation, "limits", LimitsSettings())


def test_an_unset_namespace_still_caps_the_source_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_env(monkeypatch)

    payload = topic_generation._source_payload(_sources(40, excerpt_len=10))

    assert len(payload) == 16


def test_an_unset_namespace_still_clips_excerpt_and_total(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Six 4,000-character excerpts is the 24,000-character budget, and the
    loop stops there — the shape today's deployments depend on."""
    _apply_env(monkeypatch)

    payload = topic_generation._source_payload(_sources(40, excerpt_len=5_000))

    assert [len(entry["excerpt"]) for entry in payload] == [4_000] * 6


def test_an_unset_namespace_still_clips_retrieved_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_env(monkeypatch)

    context = topic_generation._retrieved_context(
        {"sources": [{"title": "Notes", "content": "x" * 9_000}]}
    )

    assert len(context) == 4_000


@pytest.mark.asyncio
async def test_an_unset_namespace_still_caps_the_kb_inventory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_env(monkeypatch)
    requested: dict[str, int] = {}

    def resolve(kb_ref: str, *, limit: int) -> SimpleNamespace:
        requested["limit"] = limit
        return SimpleNamespace(enumerable=True, documents=[], omitted=0)

    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_manifest", resolve
    )

    await topic_generation._knowledge_base_inventory("mechanics-kb")

    assert requested == {"limit": 60}


def test_max_sources_override_reaches_the_prompt_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_env(monkeypatch, max_sources=64)

    payload = topic_generation._source_payload(_sources(80, excerpt_len=10))

    assert len(payload) == 64


def test_max_source_excerpt_override_reaches_the_prompt_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Narrower excerpts, same 16-source cap: without the override this payload
    is six 4,000-character blocks, so the shape below is only reachable through
    the configured clip."""
    _apply_env(monkeypatch, max_source_excerpt=1_000)

    payload = topic_generation._source_payload(_sources(40, excerpt_len=5_000))

    assert [len(entry["excerpt"]) for entry in payload] == [1_000] * 16


def test_max_source_excerpt_override_reaches_retrieved_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_env(monkeypatch, max_source_excerpt=900)

    context = topic_generation._retrieved_context(
        {"sources": [{"title": "Notes", "content": "x" * 9_000}]}
    )

    assert len(context) == 900


def test_max_source_total_override_reaches_the_prompt_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The budget stops the loop mid-source, so a raised source count only
    matters as far as the total allows."""
    _apply_env(monkeypatch, max_sources=64, max_source_total=6_000)

    payload = topic_generation._source_payload(_sources(40, excerpt_len=5_000))

    assert [len(entry["excerpt"]) for entry in payload] == [4_000, 2_000]


@pytest.mark.asyncio
async def test_max_source_excerpt_override_reaches_file_grounding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_env(monkeypatch, max_source_excerpt=1_500)
    asked: dict[str, int] = {}

    async def extract(path: object, *, max_chars: int, timeout: float) -> str:
        asked["max_chars"] = max_chars
        return "y" * 9_000

    monkeypatch.setattr(
        "deeptutor.utils.document_extractor.extract_text_from_path_isolated", extract
    )
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_document_path",
        lambda kb_ref, rel_path: Path("/tmp/lecture.pdf"),
    )
    source = _sources(1, excerpt_len=0)[0].model_copy(
        update={"kind": TopicSourceKind.FILE, "metadata": {"kb_name": "mechanics-kb"}}
    )

    grounded = await topic_generation._ground_file_source(source)

    assert asked == {"max_chars": 1_500}
    assert len(grounded.excerpt) == 1_500


@pytest.mark.asyncio
async def test_max_kb_documents_override_reaches_the_inventory_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_env(monkeypatch, max_kb_documents=5)
    requested: dict[str, int] = {}

    def resolve(kb_ref: str, *, limit: int) -> SimpleNamespace:
        requested["limit"] = limit
        return SimpleNamespace(enumerable=True, documents=[], omitted=0)

    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_manifest", resolve
    )

    await topic_generation._knowledge_base_inventory("mechanics-kb")

    assert requested == {"limit": 5}


#: Run inside a fresh interpreter: proves the namespace is read at process start
#: and lands on the object the call sites consult, not only on a settings class
#: a test constructs by hand.
_LIMIT_PROBE = """
import json
from deeptutor.config import settings as config_settings
from deeptutor.learning import topic_generation

sources = [
    topic_generation.TopicSource(
        id=f"source-{index}",
        kind=topic_generation.TopicSourceKind.KNOWLEDGE_BASE,
        source_id=f"kb-{index}",
        label=f"Source {index}",
        excerpt="x" * 10,
        position=index,
    )
    for index in range(80)
]
print(
    json.dumps(
        {
            "declared": config_settings.limits.topic_generation.max_sources,
            "wired": topic_generation.limits.topic_generation.max_sources,
            "payload": len(topic_generation._source_payload(sources)),
        }
    )
)
"""


@pytest.mark.parametrize(
    "env_override, expected",
    [
        (None, 16),
        ("64", 64),
    ],
)
def test_the_namespace_resolves_for_a_fresh_process(
    env_override: str | None, expected: int
) -> None:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("DEEPTUTOR_LIMITS__")
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env_override is not None:
        env[_ENV_NAMESPACE + "MAX_SOURCES"] = env_override

    result = subprocess.run(
        [sys.executable, "-c", _LIMIT_PROBE],
        cwd=str(_REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "declared": expected,
        "wired": expected,
        "payload": expected,
    }