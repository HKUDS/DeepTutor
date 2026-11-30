"""Obsidian loop capability — agentic retrieval & authoring over a live vault.

Active whenever the user's selected knowledge base is a connected Obsidian
vault (resolved by :mod:`deeptutor.capabilities.obsidian.binding`). As a
:class:`KnowledgeCapability` it owns the turn: the chat loop runs exclusively
on the nine Obsidian tools (plus the ``ask_user`` floor), navigating and
editing the vault's Markdown directly rather than retrieving flattened chunks.

The vault root is injected into each tool call as ``_vault_path`` server-side;
the model never supplies it.
"""

from __future__ import annotations

from importlib import resources
from typing import Any

from deeptutor.capabilities.obsidian.binding import obsidian_vault_refs, vault_for_turn
from deeptutor.capabilities.obsidian.tools import OBSIDIAN_TOOL_NAMES
from deeptutor.capabilities.protocol import KnowledgeCapability, PromptBlock
from deeptutor.core.context import UnifiedContext
from deeptutor.services.prompt.lookup import prompt_text as _prompt_text


class ObsidianCapability(KnowledgeCapability):
    """Turn-scoped integration for a connected Obsidian vault."""

    name = "obsidian"
    owned_tools = OBSIDIAN_TOOL_NAMES
    coexisting_tools = ("web_search", "web_fetch")

    def is_active(self, context: UnifiedContext) -> bool:
        return vault_for_turn(context) is not None

    def owned_kbs(self, context: UnifiedContext) -> set[str]:
        # The selected vault KB(s) are read/authored through the Obsidian tools,
        # never through rag — exclude them so co-selected LlamaIndex KBs keep
        # their rag surface (issue #650).
        return obsidian_vault_refs(context)

    def system_block(
        self,
        context: UnifiedContext,
        *,
        language: str,
        prompts: dict[str, Any],
    ) -> PromptBlock | None:
        binding = vault_for_turn(context)
        if binding is None:
            return None
        override = _prompt_text(prompts, ("obsidian", "system"))
        content = override or _load_system_prompt(language)
        # The name is per-turn data and lives in the ``obsidian_vault`` snapshot; a
        # custom override that still carries the legacy placeholder keeps working.
        return PromptBlock("obsidian", content.replace("{vault_name}", binding["name"]))

    def runtime_snapshot(
        self,
        context: UnifiedContext,
        *,
        language: str,
        prompts: dict[str, Any],
    ) -> PromptBlock | None:
        _ = prompts
        binding = vault_for_turn(context)
        if binding is None:
            return None
        if str(language or "").lower().startswith("zh"):
            return PromptBlock("obsidian_vault", f"已连接的 Obsidian 知识库：**{binding['name']}**")
        return PromptBlock("obsidian_vault", f"Connected Obsidian vault: **{binding['name']}**")

    def augment_kwargs(
        self,
        tool_name: str,
        kwargs: dict[str, Any],
        context: UnifiedContext,
    ) -> dict[str, Any]:
        if tool_name not in OBSIDIAN_TOOL_NAMES:
            return kwargs
        binding = vault_for_turn(context)
        if binding is None:
            return kwargs
        # Server-owned: overwrite any model-supplied value so the path can't be
        # forged to read/write outside the connected vault.
        updated = dict(kwargs)
        updated["_vault_path"] = binding["path"]
        return updated

    def pre_loop_seed(self, context: UnifiedContext) -> str:
        _ = context
        return ""


def _load_system_prompt(language: str) -> str:
    lang = "zh" if language.lower().startswith("zh") else "en"
    prompt = resources.files(__package__).joinpath("prompts", lang, "system.md")
    return prompt.read_text(encoding="utf-8").strip()


__all__ = ["ObsidianCapability"]
