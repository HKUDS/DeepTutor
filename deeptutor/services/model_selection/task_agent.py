"""Build an agent bound to the Settings task model (the fast model for small, targeted calls)."""

from __future__ import annotations

from contextlib import contextmanager
import inspect
from typing import Any, Callable, TypeVar

A = TypeVar("A")


def task_model_agent(factory: Callable[..., A]) -> A | None:
    """``factory(api_key=, base_url=, api_version=)`` on the task model, at its reasoning level.

    Returns None when no task model is configured or it cannot be resolved, so callers can
    fall back to their main-model agent.
    """
    try:
        from deeptutor.services.config.model_catalog import get_model_catalog_service
        from deeptutor.services.config.provider_runtime import resolve_llm_runtime_config
        from deeptutor.services.llm.config import (
            reset_scoped_llm_config,
            set_scoped_llm_config,
        )
        from deeptutor.services.model_selection.runtime import llm_config_from_resolved
        from deeptutor.services.model_selection.tasks import (
            TASK_SERVICE,
            catalog_for_task,
            task_service_configured,
        )

        catalog = catalog_for_task(get_model_catalog_service().load(), None)
        if not task_service_configured(catalog):
            return None
        config = llm_config_from_resolved(
            resolve_llm_runtime_config(catalog, service_name=TASK_SERVICE)
        )
    except Exception:
        return None

    # Install the task config during construction as well as each LLM call so
    # BaseAgent.__init__ and factory._resolve_call_config never inherit the
    # main model's api_version, credentials, extra_headers, or context_window.
    @contextmanager
    def _task_llm_config():
        token = set_scoped_llm_config(config)
        try:
            yield
        finally:
            reset_scoped_llm_config(token)

    with _task_llm_config():
        agent: Any = factory(
            api_key=config.api_key,
            base_url=config.base_url,
            api_version=getattr(config, "api_version", None),
        )
    agent.model = config.model
    agent.binding = getattr(config, "binding", None) or agent.binding
    effort = getattr(config, "reasoning_effort", None)

    stream = getattr(agent, "stream_llm", None)
    if callable(stream):

        def _stream_llm(*args: Any, **kwargs: Any) -> Any:
            call_kwargs = dict(kwargs)
            if call_kwargs.get("reasoning_effort") is None and effort:
                call_kwargs["reasoning_effort"] = effort
            if inspect.isasyncgenfunction(stream):

                async def _generate():
                    iterator = stream(*args, **call_kwargs).__aiter__()
                    try:
                        while True:
                            # Async generators share their caller's context, so
                            # scope each advance instead of holding it across yield.
                            with _task_llm_config():
                                try:
                                    chunk = await iterator.__anext__()
                                except StopAsyncIteration:
                                    return
                            yield chunk
                    finally:
                        aclose = getattr(iterator, "aclose", None)
                        if callable(aclose):
                            with _task_llm_config():
                                await aclose()

                return _generate()
            if inspect.iscoroutinefunction(stream):

                async def _await():
                    with _task_llm_config():
                        return await stream(*args, **call_kwargs)

                return _await()
            with _task_llm_config():
                return stream(*args, **call_kwargs)

        agent.stream_llm = _stream_llm

    call = getattr(agent, "call_llm", None)
    if callable(call):

        def _call_llm(*args: Any, **kwargs: Any) -> Any:
            if inspect.iscoroutinefunction(call):

                async def _await():
                    with _task_llm_config():
                        return await call(*args, **kwargs)

                return _await()
            with _task_llm_config():
                return call(*args, **kwargs)

        agent.call_llm = _call_llm
    return agent


__all__ = ["task_model_agent"]
