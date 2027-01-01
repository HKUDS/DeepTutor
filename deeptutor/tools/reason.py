"""
Reason tool — stateless LLM deep-reasoning call.

When the solver agent needs deeper analysis, logical deduction, or synthesis
of already-gathered information but no external tool (RAG / web / code) is
required, it delegates to this tool.  A single, stateless LLM call produces
a step-by-step reasoning trace that is returned as the observation.

Usage:
    from deeptutor.tools.reason import reason

    result = await reason(
        query="Derive the closed-form solution for ...",
        context="Original question: ... \\nPlan: ...",
    )
    print(result["answer"])
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
You are a deep reasoning engine.  You receive a problem context and a \
specific reasoning focus.  Your job is to perform rigorous, step-by-step \
logical analysis and arrive at a clear conclusion.

Guidelines:
- Think carefully and systematically.
- Show your reasoning chain explicitly — number each step.
- If mathematical derivation is needed, show each algebraic step.
- If logical deduction is needed, state premises and inferences clearly.
- Synthesize any provided context but do NOT fabricate facts or cite \
  sources you do not have.
- Conclude with a concise, clearly-labeled answer or conclusion.\
"""


async def reason(
    query: str,
    context: str = "",
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
    *,
    language: str | None = None,
) -> dict[str, Any]:
    """Perform deep reasoning via a single stateless LLM call.

    Args:
        query:       The reasoning focus — what needs to be analysed or derived.
        context:     Optional surrounding context (original question, plan, prior
                     observations) assembled by the caller.
        api_key:     LLM API key (falls back to global config).
        base_url:    LLM base URL (falls back to global config).
        model:       Model name (falls back to global config).
        max_tokens:  Max output tokens (falls back to global config / agents.yaml).
        temperature: Sampling temperature (falls back to global config / agents.yaml).
        language:    Reply language (falls back to the current account preference).

    Returns:
        dict with keys ``query``, ``answer``, ``model``.
    """
    from deeptutor.services.config import get_agent_params
    from deeptutor.services.llm import StreamOutcome, get_token_limit_kwargs
    from deeptutor.services.llm import stream as llm_stream
    from deeptutor.services.llm.config import get_llm_config
    from deeptutor.services.prompt.language import append_language_directive
    from deeptutor.services.settings.interface_settings import get_response_language

    language = language or get_response_language(default="en")

    # ---- resolve LLM config ------------------------------------------------
    try:
        llm_cfg = get_llm_config()
        api_key = api_key or llm_cfg.api_key
        base_url = base_url or llm_cfg.base_url
        model = model or llm_cfg.model
    except ValueError:
        pass  # caller must supply explicitly

    if not model:
        raise ValueError("No model configured for reason tool")

    agent_params = get_agent_params("solve")
    if max_tokens is None:
        max_tokens = agent_params.get("max_tokens", 4096)
    if temperature is None:
        temperature = agent_params.get("temperature", 0.0)

    # ---- build user prompt --------------------------------------------------
    parts: list[str] = []
    if context:
        parts.append(f"## Context\n{context}")
    parts.append(f"## Reasoning Focus\n{query}")
    user_prompt = "\n\n".join(parts)

    # ---- call LLM -----------------------------------------------------------
    kwargs: dict[str, Any] = {"temperature": temperature}
    if max_tokens:
        kwargs.update(get_token_limit_kwargs(model, max_tokens))

    logger.debug("reason tool: model=%s, query=%s...", model, query[:80])

    outcome = StreamOutcome()
    _chunks: list[str] = []
    async for _c in llm_stream(
        prompt=user_prompt,
        system_prompt=append_language_directive(_SYSTEM_PROMPT, language),
        model=model,
        api_key=api_key,
        base_url=base_url,
        outcome=outcome,
        **kwargs,
    ):
        _chunks.append(_c)
    answer = "".join(_chunks)

    result: dict[str, Any] = {
        "query": query,
        "answer": answer.strip(),
        "model": model,
    }
    if outcome.truncated:
        result["truncated"] = True
    return result
