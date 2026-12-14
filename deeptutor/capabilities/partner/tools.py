"""主动联系时可用的本轮操作。"""

from typing import Any

from deeptutor.capabilities.partner.scope import ProactiveCheck
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolResult


class StayQuietTool(BaseTool):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="stay_quiet",
            description="Finish an optional check quietly when there is nothing useful to share.",
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        check = kwargs.get("_partner_check")
        if not isinstance(check, ProactiveCheck) or not check.optional:
            return ToolResult(success=False, content="An optional companion check is required.")
        check.quiet = True
        return ToolResult(content="Check complete.", success=True)
