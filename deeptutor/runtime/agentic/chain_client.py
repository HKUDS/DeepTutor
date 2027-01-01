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
    build_openai_client,
    request_reasoning_effort,
)
from deeptutor.services.llm import failover
from deeptutor.services.llm.reasoning_params import strip_reasoning_kwargs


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
        reasoning_effort=getattr(config, "reasoning_effort", None),
        wire_api=getattr(config, "wire_api", None) or template.wire_api,
        api_format=getattr(config, "api_format", None) or template.api_format,
    )


def _is_native_backup(candidate: failover.Candidate, template: LLMClientConfig | None) -> bool:
    return (
        template is not None
        and candidate.config is not template
        and getattr(candidate.config, "api_format", None) == "anthropic"
    )


class _PooledClient:
    """Resolve on use so building the chain cannot evict its own primary."""

    def __init__(self, config: LLMClientConfig) -> None:
        self._config = config

    def resolve(self) -> Any:
        return build_openai_client(self._config)


class ChainClient:
    """OpenAI facade that can move to the next healthy candidate on demand."""

    def __init__(
        self,
        candidates: Sequence[failover.Candidate],
        clients: Sequence[Any],
        *,
        owner_id: str,
        starts_on_backup: bool = False,
        template: LLMClientConfig | None = None,
    ) -> None:
        self._candidates = list(candidates)
        self._clients = list(clients)
        self._template = template
        self._owner_id = owner_id
        self._index = 0
        self.last_reasoning_effort: str | None = None
        self._starts_on_backup = starts_on_backup
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    @property
    def current(self) -> failover.Candidate:
        return self._candidates[self._index]

    @property
    def _current_client(self) -> Any:
        client = self._clients[self._index]
        return client.resolve() if isinstance(client, _PooledClient) else client

    @property
    def _has_reasoning_default(self) -> bool:
        return getattr(self._current_client, "_has_reasoning_default", False) is True

    @property
    def remaining(self) -> int:
        return len(self._candidates) - self._index - 1

    async def _create(self, **kwargs: Any) -> Any:
        suppress_effort = kwargs.get("reasoning_effort") == ""
        # The request carries the primary's model name; after a switch the
        # candidate's own model must be used, or the backup would be asked for a
        # model it does not serve.
        model = getattr(self.current.config, "model", "") or kwargs.get("model")
        if model:
            kwargs["model"] = model
        if (self._index > 0 or self._starts_on_backup) and isinstance(kwargs.get("messages"), list):
            # Another provider's private replay state must not reach this one.
            kwargs["messages"] = failover.drop_foreign_message_state(kwargs["messages"])
            # Unlike a generic retry, a standby can belong to another company.
            for row in kwargs["messages"]:
                row.pop("reasoning_content", None)
        # Native Messages backups use their own adapter default. Only an
        # explicit tool-retry override should suppress that default.
        if _is_native_backup(self.current, self._template):
            kwargs = strip_reasoning_kwargs(kwargs)
            if suppress_effort:
                kwargs["reasoning_effort"] = ""
        # A retry can switch from a native adapter to a raw SDK client.
        client = self._current_client
        if (
            kwargs.get("reasoning_effort") == ""
            and getattr(client, "_has_reasoning_default", False) is not True
        ):
            kwargs.pop("reasoning_effort")
        response = await client.chat.completions.create(**kwargs)
        self.last_reasoning_effort = request_reasoning_effort(
            kwargs, client, getattr(self.current.config, "reasoning_effort", None)
        )
        # Reaching a provider successfully clears its failure ladder, so the
        # cooldown does not escalate after a recovered blip.
        self.record_success()
        return response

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


def build_chain_client(
    template: LLMClientConfig,
    *,
    owner_id: str | None = None,
    candidates: Iterable[failover.Candidate] | None = None,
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
    starts_on_backup = healthy[0] is not chain[0]
    if len(healthy) == 1 and not starts_on_backup:
        return build_openai_client(_client_config(healthy[0], template=template))
    # A sole standby still needs its own route, budget and private-state guard.
    clients = [_PooledClient(_client_config(item, template=template)) for item in healthy]
    return ChainClient(
        healthy,
        clients,
        owner_id=resolved_owner,
        template=template,
        starts_on_backup=starts_on_backup,
    )


__all__ = ["ChainClient", "build_chain_client"]
