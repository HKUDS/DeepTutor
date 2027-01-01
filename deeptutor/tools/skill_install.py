"""Offer to install a skill the user attached to the conversation.

The model decides that an attachment is a skill the user wants; the tool checks
the real file and shows a card. Only the card's Install button installs, and
the server then copies the original files, so text inside a package can talk
the model into showing a card but never into installing anything.
"""

from __future__ import annotations

import asyncio
from typing import Any

from deeptutor.core.tool_protocol import (
    BaseTool,
    ToolDefinition,
    ToolParameter,
    ToolPromptHints,
    ToolResult,
)
from deeptutor.tools.prompting import load_prompt_hints

#: Metadata key ``web/lib/skill-install.ts`` reads the card from.
SKILL_INSTALL_META_KEY = "skill_install"


class ProposeSkillInstallTool(BaseTool):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="propose_skill_install",
            description=(
                "Offer to install one Agent Skill from a ZIP or Markdown file the user attached. "
                "Checks the file and shows a card below your reply; only the user can press "
                "Install. The original files are copied, so never rewrite them here."
            ),
            parameters=[
                ToolParameter(
                    name="source_id",
                    type="string",
                    description="The attachment's id in [Attached Sources], e.g. 'at-1f2e3d'.",
                ),
                ToolParameter(
                    name="folder",
                    type="string",
                    description=(
                        "The skill's folder inside the ZIP. Needed only when it holds several."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="name",
                    type="string",
                    description=(
                        "Lowercase words joined by hyphens. Pass only when the file has no usable "
                        "name or the user asked for another one."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="description",
                    type="string",
                    description=(
                        "What the skill does and when to use it. Pass only when the file has none."
                    ),
                    required=False,
                ),
            ],
        )

    def get_prompt_hints(self, language: str = "en") -> ToolPromptHints:
        return load_prompt_hints(self.name, language=language)

    async def execute(self, **kwargs: Any) -> ToolResult:
        from deeptutor.services.skill import get_skill_service
        from deeptutor.services.skill.attachment import inspect_attached_skill
        from deeptutor.services.skill.service import (
            InvalidSkillNameError,
            InvalidTagError,
            SkillImportError,
        )
        from deeptutor.services.workspace.context import current_workspace_id

        def text(key: str) -> str:
            return str(kwargs.get(key) or "").strip()

        session_id = text("_session_id")
        attachment_id = text("source_id").removeprefix("at-")
        if not session_id or not attachment_id:
            return ToolResult(content="Error: source_id is required.", success=False)
        name, description = text("name") or None, text("description") or None
        try:
            skill = await asyncio.to_thread(
                inspect_attached_skill,
                session_id,
                attachment_id,
                folder=text("folder"),
                name=name,
                description=description,
            )
        except InvalidSkillNameError as exc:
            return ToolResult(content=f"Error: {exc} Pass a valid `name`.", success=False)
        except (SkillImportError, InvalidTagError) as exc:
            return ToolResult(
                content=(
                    f"Error: {exc} No card was shown. If the file only lacks a name or a "
                    "description, call again and pass it."
                ),
                success=False,
            )

        own = {info.name for info in get_skill_service().list_skills() if info.source == "user"}
        lines = [
            f"A card offering `{skill.name}` is shown below your reply. Nothing is installed "
            "until the user presses Install; it can be used from their next message on.",
            f"Files: {len(skill.files)}.",
        ]
        if skill.scripts:
            lines.append(
                f"Scripts: {', '.join(skill.scripts[:10])}. They are installed as text you can "
                "read; they cannot be run directly."
            )
        if skill.skipped:
            lines.append(f"Left out (unsupported type or size): {', '.join(skill.skipped[:10])}.")
        if skill.name in own:
            lines.append(
                "The user already has a skill with this name; the card asks before replacing it."
            )
        return ToolResult(
            content="\n".join(lines),
            metadata={
                SKILL_INSTALL_META_KEY: {
                    "session_id": session_id,
                    "workspace_id": current_workspace_id(),
                    "attachment_id": attachment_id,
                    "folder": skill.folder,
                    "rename_to": name or "",
                    "fallback_description": description or "",
                    "name": skill.name,
                    "description": skill.description,
                    "file_count": len(skill.files),
                    "script_count": len(skill.scripts),
                    "skipped": list(skill.skipped),
                }
            },
        )


__all__ = ["SKILL_INSTALL_META_KEY", "ProposeSkillInstallTool"]
