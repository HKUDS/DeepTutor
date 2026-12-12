"""Query-time Search-Judge-Expand multi-hop retrieval for SAG2."""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
import json
import logging
import re
from typing import Any

from .config import SAG2Config
from .lexical_store import PassageHit, SAG2LexicalStore, tokenize_for_fts

logger = logging.getLogger(__name__)

DecisionCallable = Callable[[str, Sequence[PassageHit]], Awaitable[dict[str, Any]]]

_CJK_TERM_RE = re.compile(r"[\u4e00-\u9fff]{2,6}")
_ASCII_TERM_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,}")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "have",
        "will",
        "into",
        "when",
        "what",
        "which",
        "where",
        "about",
        "document",
    }
)


@dataclass(frozen=True)
class JudgeVerdict:
    """Structured decision returned by the query-time evidence judge."""

    selected_ids: tuple[int, ...]
    scores: dict[int, float]
    bridge_terms: tuple[str, ...]
    sufficient: bool
    judge_mode: str


def extract_lexical_bridge_terms(
    query: str,
    passages: Sequence[PassageHit],
    *,
    max_terms: int = 4,
) -> list[str]:
    """Deterministic offline bridge-term extractor for multi-hop expansion."""
    query_tokens = set(tokenize_for_fts(query).split())
    counts: Counter[str] = Counter()
    for hit in passages[:4]:
        for term in _CJK_TERM_RE.findall(hit.content):
            if term not in query and term not in query_tokens:
                counts[term] += 2
        for term in _ASCII_TERM_RE.findall(hit.content):
            lower = term.lower()
            if lower not in _STOPWORDS and lower not in query_tokens:
                counts[term] += 1
    return [term for term, _ in counts.most_common(max_terms)]


def _parse_judge_payload(raw_text: str) -> dict[str, Any] | None:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None


async def _default_llm_judge(query: str, candidates: Sequence[PassageHit]) -> dict[str, Any]:
    """Use DeepTutor's active fast LLM for structured evidence judgment."""
    from deeptutor.services.llm import complete

    listing = "\n\n".join(
        f"[{hit.passage_id}] ({hit.file_name} @ {hit.locator}): {hit.content[:450]}"
        for hit in candidates
    )
    prompt = (
        "You are a precision evidence judge for multi-hop retrieval.\n"
        f"Query: {query}\n\n"
        f"Candidate passages:\n{listing}\n\n"
        "Return strict JSON only with keys:\n"
        '- "selected_ids": list of integer passage IDs that directly help answer the query\n'
        '- "scores": object mapping string passage_id to float 0.0..1.0\n'
        '- "bridge_terms": up to 4 concise entity/formula/concept terms from the passages '
        "needed for a follow-up hop search (empty if already complete)\n"
        '- "sufficient": boolean\n'
    )
    raw = await complete(prompt=prompt, system_prompt="Return valid JSON only.")
    parsed = _parse_judge_payload(str(raw or ""))
    if parsed is None:
        raise ValueError("Judge returned non-JSON response")
    return parsed


async def _judge_candidates(
    query: str,
    candidates: Sequence[PassageHit],
    *,
    config: SAG2Config,
    decision_fn: DecisionCallable | None = None,
) -> JudgeVerdict:
    if not candidates:
        return JudgeVerdict((), {}, (), True, "empty")

    if config.mode == "lexical":
        return JudgeVerdict(
            selected_ids=tuple(hit.passage_id for hit in candidates[: config.final_top_k]),
            scores={hit.passage_id: hit.bm25_score for hit in candidates},
            bridge_terms=(),
            sufficient=True,
            judge_mode="lexical",
        )

    caller = decision_fn
    if caller is None and config.mode != "lexical":
        caller = _default_llm_judge

    if caller is not None:
        try:
            data = await caller(query, candidates)
            valid_ids = {hit.passage_id for hit in candidates}
            raw_selected = data.get("selected_ids") or []
            selected = tuple(
                int(pid) for pid in raw_selected if isinstance(pid, (int, str)) and int(pid) in valid_ids
            )
            raw_scores = data.get("scores") if isinstance(data.get("scores"), dict) else {}
            scores: dict[int, float] = {}
            for key, val in raw_scores.items():
                try:
                    pid = int(key)
                    if pid in valid_ids:
                        scores[pid] = max(0.0, min(1.0, float(val)))
                except (TypeError, ValueError):
                    continue
            bridge = tuple(
                str(term).strip()
                for term in (data.get("bridge_terms") or [])
                if str(term).strip()
            )[: config.max_bridge_terms]
            sufficient = bool(data.get("sufficient", not bridge))
            if not selected:
                selected = tuple(hit.passage_id for hit in candidates[: config.final_top_k])
            return JudgeVerdict(
                selected_ids=selected,
                scores=scores,
                bridge_terms=bridge,
                sufficient=sufficient,
                judge_mode="decision_model",
            )
        except Exception as exc:
            logger.debug("SAG2 query-time judge fell back to lexical mode: %s", exc)

    bridge_terms = tuple(
        extract_lexical_bridge_terms(query, candidates, max_terms=config.max_bridge_terms)
    )
    return JudgeVerdict(
        selected_ids=tuple(hit.passage_id for hit in candidates[: config.final_top_k]),
        scores={hit.passage_id: hit.bm25_score for hit in candidates},
        bridge_terms=bridge_terms,
        sufficient=not bridge_terms,
        judge_mode="lexical_fallback",
    )


async def search_judge_expand(
    store: SAG2LexicalStore,
    query: str,
    *,
    config: SAG2Config,
    document_keys: Sequence[str] | None = None,
    decision_fn: DecisionCallable | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Execute SAG2 Search -> Judge -> Expand multi-hop retrieval."""
    hop1 = store.search_bm25(
        query,
        top_k=config.initial_top_k,
        document_keys=document_keys,
        hop=1,
    )
    if not hop1:
        return [], {"hops_executed": 1, "judge_mode": "empty", "bridge_terms": []}

    verdict = await _judge_candidates(query, hop1, config=config, decision_fn=decision_fn)
    merged: dict[int, PassageHit] = {hit.passage_id: hit for hit in hop1}
    scores: dict[int, float] = dict(verdict.scores)
    all_bridge_terms: list[str] = list(verdict.bridge_terms)
    hops_executed = 1

    if config.max_hops > 1 and verdict.bridge_terms and not verdict.sufficient:
        expanded_query = f"{query} {' '.join(verdict.bridge_terms)}"
        hop2 = store.search_bm25(
            expanded_query,
            top_k=config.initial_top_k,
            document_keys=document_keys,
            hop=2,
        )
        hops_executed = 2
        for hit in hop2:
            if hit.passage_id not in merged:
                merged[hit.passage_id] = hit
                scores.setdefault(hit.passage_id, hit.bm25_score * 0.95)

    selected_set = set(verdict.selected_ids)

    def _sort_key(hit: PassageHit) -> tuple[int, float, int]:
        in_selected = 1 if hit.passage_id in selected_set else 0
        rank_val = scores.get(hit.passage_id, hit.bm25_score)
        return (-in_selected, -rank_val, hit.hop)

    ranked = sorted(merged.values(), key=_sort_key)[: config.final_top_k]
    sources = [hit.to_source_dict(judge_score=scores.get(hit.passage_id)) for hit in ranked]
    meta = {
        "hops_executed": hops_executed,
        "judge_mode": verdict.judge_mode,
        "bridge_terms": all_bridge_terms,
    }
    return sources, meta
