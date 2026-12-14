"""OpenAI-shaped client over an ordered provider chain (issue #2693 P1).

The agent loop streams through an OpenAI-compatible facade, and a streaming
failure surfaces during iteration — after the loop has already decided it can
retry because nothing was emitted. So this wrapper does not try to fail over
inside ``create``: it exposes :meth:`advance`, which the loop calls in its
existing "failed before output, retrying" branch. That keeps the switch on the
one path that already knows no output escaped, and needs no change to how a
stream is consumed.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable, Sequence

from deeptutor.runtime.agentic.client import (
    LLMClientConfig,
    build_completion_kwargs,
    build_openai_client,
)
from deeptutor.services.llm import failover
from deeptutor.services.llm.request_compat import (
    is_reasoning_effort_tools_incompatible,
    without_reasoning_effort,
)

#: Request fields the loop derives from the *primary's* binding and model
#: (``build_completion_kwargs``): sampling, the token-limit key, reasoning
#: effort and provider thinking flags. A backup must get its own.
_MODEL_SCOPED_KWARGS = (
    "temperature",
    "max_tokens",
    "max_completion_tokens",
    "reasoning_effort",
    "extra_body",
)


def _client_config(candidate: failover.Candidate, *, template: LLMClientConfig) -> LLMClientConfig:
    """Per-candidate client config, inheriting the turn's transport settings."""
    config = candidate.config
    return LLMClientConfig(
        binding=getattr(config, "provider_name", None) or template.binding,
        model=getattr(config, "model", None) or template.model,
        api_key=getattr(config, "api_key", None) or template.api_key,
        base_url=getattr(config, "base_url", None) or template.base_url,
        api_version=getattr(config, "api_version", None) or template.api_version,
        extra_headers=getattr(config, "extra_headers", None) or template.extra_headers,
        reasoning_effort=(getattr(config, "reasoning_effort", None) or template.reasoning_effort),
        wire_api=getattr(config, "wire_api", None) or template.wire_api,
        api_format=getattr(config, "api_format", None) or template.api_format,
    )


class ChainClient:
    """OpenAI facade that can move to the next healthy candidate on demand."""

    def __init__(
        self,
        candidates: Sequence[failover.Candidate],
        clients: Sequence[Any],
        *,
        owner_id: str,
        template: LLMClientConfig | None = None,
        temperature: float | None = None,
    ) -> None:
        self._candidates = list(candidates)
        self._clients = list(clients)
        self._owner_id = owner_id
        # The config the caller built its request for. A candidate with any
        # other config gets the model-scoped request fields rebuilt for it.
        self._template = template
        self._temperature = temperature
        # Candidates that rejected reasoning effort together with tools. The
        # rebuild below would otherwise add their configured effort back on
        # the caller's retry without it.
        self._omit_reasoning_effort: set[int] = set()
        # What the active client was last asked to send, after the rebuild.
        self.last_request_kwargs: dict[str, Any] | None = None
        self._index = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    @property
    def current(self) -> failover.Candidate:
        return self._candidates[self._index]

    @property
    def _provider(self) -> Any:
        # The loop attaches its retry observer to the active client's provider.
        return getattr(self._clients[self._index], "_provider", None)

    @property
    def _threads_session_id(self) -> bool:
        return bool(getattr(self._clients[self._index], "_threads_session_id", False))

    @property
    def remaining(self) -> int:
        return len(self._candidates) - self._index - 1

    async def _create(self, **kwargs: Any) -> Any:
        # The request carries the primary's model name; after a switch the
        # candidate's own model must be used, or the backup would be asked for a
        # model it does not serve.
        model = getattr(self.current.config, "model", "") or kwargs.get("model")
        if model:
            kwargs["model"] = model
        kwargs = self._retarget_model_kwargs(kwargs)
        if self._index > 0 and isinstance(kwargs.get("messages"), list):
            # Another provider's private replay state must not reach this one.
            kwargs["messages"] = failover.drop_foreign_message_state(kwargs["messages"])
        self.last_request_kwargs = kwargs
        try:
            response = await self._clients[self._index].chat.completions.create(**kwargs)
        except Exception as exc:
            if (
                kwargs.get("tools")
                and without_reasoning_effort(kwargs) is not None
                and is_reasoning_effort_tools_incompatible(exc)
            ):
                self._omit_reasoning_effort.add(self._index)
            raise
        # Reaching a provider successfully clears its failure ladder, so the
        # cooldown does not escalate after a recovered blip.
        self.record_success()
        return response

    def _retarget_model_kwargs(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        """Rebuild the primary's model-scoped fields for the current candidate.

        The loop composes ``temperature``, the token-limit key, reasoning
        effort and thinking flags from the primary's binding and model. Sent
        unchanged to a backup on another provider they are rejected outright
        (OpenAI: "Unrecognized request arguments supplied: reasoning_effort,
        thinking"), so the switch that should have saved the turn fails it.
        """
        if self._template is None:
            return kwargs
        config = self.current.config
        if config is None or config is self._template:
            return kwargs
        max_tokens = kwargs.get("max_completion_tokens", kwargs.get("max_tokens"))
        temperature = (
            self._temperature if self._temperature is not None else kwargs.get("temperature", 0.7)
        )
        retargeted = {
            key: value for key, value in kwargs.items() if key not in _MODEL_SCOPED_KWARGS
        }
        model = getattr(config, "model", None) or kwargs.get("model")
        binding = getattr(config, "provider_name", None) or getattr(config, "binding", None)
        candidate_kwargs = build_completion_kwargs(
            temperature=float(temperature),
            model=model,
            max_tokens=int(max_tokens) if max_tokens is not None else 4096,
            binding=binding,
            reasoning_effort=getattr(config, "reasoning_effort", None),
            context_window=getattr(config, "context_window", None),
        )
        if max_tokens is None:
            candidate_kwargs.pop("max_tokens", None)
            candidate_kwargs.pop("max_completion_tokens", None)
        retargeted.update(candidate_kwargs)
        if self._index in self._omit_reasoning_effort:
            retargeted = without_reasoning_effort(retargeted) or retargeted
        return retargeted

    def advance(self) -> failover.Candidate | None:
        """Switch to the next candidate that is not cooling down."""
        for index in range(self._index + 1, len(self._candidates)):
            candidate = self._candidates[index]
            if failover.REGISTRY.is_available(self._owner_id, candidate):
                self._index = index
                return candidate
        return None

    def record_failure(self, exc: Exception) -> str:
        return failover.REGISTRY.record_failure(self._owner_id, self.current, exc)

    def record_success(self) -> None:
        failover.REGISTRY.record_success(self._owner_id, self.current)

    async def close(self) -> None:
        for client in self._clients:
            close = getattr(client, "close", None) or getattr(client, "aclose", None)
            if callable(close):
                try:
                    result = close()
                    if hasattr(result, "__await__"):
                        await result
                except Exception:  # pragma: no cover - best-effort cleanup
                    pass


def reasoning_effort_retry_kwargs(client: Any, kwargs: dict[str, Any]) -> dict[str, Any] | None:
    """Request for the retry after an effort-with-tools rejection, or ``None``.

    Whether a retry can help depends on what the active client actually sent.
    A ``ChainClient`` rebuilds reasoning effort for a backup, so the caller's
    ``kwargs`` can lack effort that was sent (primary on Auto) or carry the
    primary's effort instead of the backup's.
    """
    sent = getattr(client, "last_request_kwargs", None)
    if not isinstance(sent, dict):
        return without_reasoning_effort(kwargs)
    if without_reasoning_effort(sent) is None:
        return None
    return without_reasoning_effort(kwargs) or dict(kwargs)


def build_chain_client(
    template: LLMClientConfig,
    *,
    owner_id: str | None = None,
    candidates: Iterable[failover.Candidate] | None = None,
    temperature: float | None = None,
) -> Any:
    """Build a ChainClient when a chain is configured, else the plain client.

    The primary is the *template* — the model this turn actually resolved (a
    user can pick a non-default model in the composer). Reading the catalog's
    active model instead would silently run the turn on a different model.
    """
    resolved_owner = owner_id or failover.current_owner()
    if candidates is None:
        primary = failover.Candidate(
            str(getattr(template, "binding", "") or "primary"),
            str(getattr(template, "model", "") or "model"),
            template,  # type: ignore[arg-type]
        )
        chain = [primary, *failover.declared_candidates(resolved_owner)]
    else:
        chain = list(candidates)
    healthy = [item for item in chain if failover.REGISTRY.is_available(resolved_owner, item)]
    if not healthy:
        # Everything is cooling down: give the primary one more chance rather
        # than turning the turn into a "no candidate" error.
        return build_openai_client(template)
    if len(healthy) == 1 and healthy[0].config is template:
        return build_openai_client(template)
    # A single usable candidate may well be the backup (primary cooling). The
    # caller still builds its request for the template's model, so the backup
    # goes through ChainClient too: it swaps in the backup's own model name and
    # request parameters instead of asking it for the primary's.
    clients = [build_openai_client(_client_config(item, template=template)) for item in healthy]
    return ChainClient(
        healthy,
        clients,
        owner_id=resolved_owner,
        template=template,
        temperature=temperature,
    )


__all__ = ["ChainClient", "build_chain_client", "reasoning_effort_retry_kwargs"]
