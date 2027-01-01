"""Optional paraphrase scoring. Disabled unless semantic routing is on."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
import threading
from typing import Protocol

from deeptutor.runtime.capability_routing.config_loader import (
    RoutingConfiguration,
    get_routing_configuration,
)
from deeptutor.runtime.capability_routing.eligibility import CandidateSet
from deeptutor.runtime.capability_routing.signals import RoutingSignals

SEMANTIC_TIMEOUT_SECONDS = 0.5
_CASUAL_SKIP = re.compile(
    r"^(?:"
    r"你好|您好|嗨|哈喽|早上好|下午好|晚上好|谢谢|感谢|多谢|明白了|懂了|好的|可以|没问题|嗯|再见|拜拜"
    r"|hi|hello|hey|thanks|thank you|got it|ok|okay|sure|bye|goodbye|good morning|good afternoon|good evening"
    r")(?:[\s!！。.,，?？~～].{0,16})?$",
    re.IGNORECASE,
)
_PURE_DEFINITION_SKIP = re.compile(
    r"^(?:什么是|請問什么是|请问什么是|what is (?:a |an |the )?)[a-z0-9\u4e00-\u9fff\s_-]{1,24}[?？]?$",
    re.IGNORECASE,
)


def _should_skip_semantic(content: str) -> bool:
    text = str(content or "").strip()
    if not text:
        return True
    if _CASUAL_SKIP.match(text):
        return True
    if _PURE_DEFINITION_SKIP.match(text):
        return True
    return False


class Embedder(Protocol):
    def embed_sync(self, texts: list[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class SemanticScoreResult:
    status: str
    scores: tuple[tuple[str, float], ...]
    reason: str
    calibrated: bool = True


def get_embedder() -> Embedder:
    from deeptutor.services.embedding.client import get_embedding_client

    return get_embedding_client()


def embedding_is_calibrated() -> bool:
    """Custom or unknown embedding setups may suggest, but must not auto-switch."""
    try:
        from deeptutor.services.embedding.config import get_embedding_config

        config = get_embedding_config()
    except Exception:
        return False
    model = str(getattr(config, "model", "") or "").strip()
    binding = str(getattr(config, "binding", "") or "").strip()
    thresholds = get_routing_configuration().thresholds
    if model and model in thresholds:
        return True
    if binding and binding in thresholds:
        return True
    # The shipped default profile is the validated first-release setup.
    return "default" in thresholds and bool(model or binding)


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / (left_norm * right_norm)


class ExampleIndex:
    """Lazy embedding index over RoutingConfiguration.paraphrase_examples."""

    def __init__(
        self,
        examples: dict[str, tuple[str, ...]] | None = None,
        embedder: Embedder | None = None,
    ) -> None:
        self._examples = examples or {}
        self._embedder = embedder
        self._vectors: dict[str, list[list[float]]] | None = None

    def _ensure_vectors(self) -> dict[str, list[list[float]]]:
        if self._vectors is not None:
            return self._vectors
        embedder = self._embedder or get_embedder()
        indexed: dict[str, list[list[float]]] = {}
        for capability, texts in self._examples.items():
            usable = [text for text in texts if str(text).strip()]
            if not usable:
                continue
            indexed[capability] = embedder.embed_sync(usable)
        self._vectors = indexed
        return indexed

    def score(self, content: str, capabilities: tuple[str, ...]) -> tuple[tuple[str, float], ...]:
        vectors = self._ensure_vectors()
        embedder = self._embedder or get_embedder()
        query = embedder.embed_sync([content])[0]
        scored: list[tuple[str, float]] = []
        for capability in capabilities:
            example_vectors = vectors.get(capability) or []
            best = max((_cosine(query, vector) for vector in example_vectors), default=0.0)
            scored.append((capability, best))
        scored.sort(key=lambda item: item[1], reverse=True)
        return tuple(scored)


_INDEX: ExampleIndex | None = None
_INDEX_FINGERPRINT: str | None = None


def _fingerprint(configuration: RoutingConfiguration, embedder: Embedder) -> str:
    examples = tuple(
        (capability, tuple(texts))
        for capability, texts in sorted(configuration.paraphrase_examples.items())
    )
    return f"{id(embedder)}:{hash(examples)}"


def _index_for(configuration: RoutingConfiguration, embedder: Embedder) -> ExampleIndex:
    global _INDEX, _INDEX_FINGERPRINT
    fingerprint = _fingerprint(configuration, embedder)
    if _INDEX is None or _INDEX_FINGERPRINT != fingerprint:
        _INDEX = ExampleIndex(dict(configuration.paraphrase_examples), embedder)
        _INDEX_FINGERPRINT = fingerprint
    return _INDEX


def score_candidates(
    signals: RoutingSignals,
    candidates: CandidateSet,
    configuration: RoutingConfiguration | None = None,
) -> SemanticScoreResult:
    if not signals.semantic_enabled:
        return SemanticScoreResult("skipped", (), "Paraphrase recognition is off.")
    if _should_skip_semantic(signals.content):
        return SemanticScoreResult("skipped", (), "Casual or definitional prompt stayed in Chat.")
    config = configuration or get_routing_configuration()
    scored_capabilities = tuple(
        dict.fromkeys(
            (
                *candidates.allowed,
                *candidates.suggest_once,
                candidates.default_capability,
            )
        )
    )
    examples = {
        capability: tuple(config.paraphrase_examples.get(capability) or ())
        for capability in scored_capabilities
    }
    if not any(examples.values()):
        return SemanticScoreResult(
            "degraded",
            (),
            "Paraphrase examples are unavailable.",
        )

    def _run() -> tuple[tuple[str, float], ...]:
        index = _index_for(config, get_embedder())
        return index.score(signals.content, scored_capabilities)

    result_box: list[tuple[tuple[str, float], ...]] = []
    error_box: list[Exception] = []
    done = threading.Event()

    def _target() -> None:
        try:
            result_box.append(_run())
        except Exception as exc:  # pragma: no cover - surfaced below
            error_box.append(exc)
        finally:
            done.set()

    # Daemon thread ensures slow embedding retries neither block routing nor
    # stall process shutdown once the routing budget expires.
    threading.Thread(target=_target, daemon=True).start()
    if not done.wait(timeout=SEMANTIC_TIMEOUT_SECONDS):
        return SemanticScoreResult("degraded", (), "Paraphrase recognition timed out.")
    if error_box:
        return SemanticScoreResult(
            "degraded",
            (),
            f"Paraphrase recognition failed: {error_box[0]}",
        )
    scores = result_box[0]
    return SemanticScoreResult(
        "scored",
        scores,
        "Paraphrase scores computed.",
        calibrated=embedding_is_calibrated(),
    )
