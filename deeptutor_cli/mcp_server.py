"""Start the external learning MCP server explicitly."""

from __future__ import annotations

import os
from pathlib import Path
import re

import typer


def register(app: typer.Typer) -> None:
    @app.command("serve")
    def serve(
        workspace: str = typer.Option(..., "--workspace", help="Workspace ID, or 'general'."),
        kb: list[str] = typer.Option([], "--kb", help="Share a LlamaIndex KB by exact name."),
        notebook: list[str] = typer.Option([], "--notebook", help="Share notebook metadata by ID."),
        notebook_content: list[str] = typer.Option(
            [], "--notebook-content", help="Share notebook metadata and text records by ID."
        ),
        session: list[str] = typer.Option([], "--session", help="Share a learning session ID."),
    ) -> None:
        """Serve only explicitly shared learning resources over local MCP stdio."""
        home = os.getenv("DEEPTUTOR_HOME", "").strip()
        if not home or not (Path(home).expanduser() / "data").is_dir():
            raise typer.BadParameter("Set DEEPTUTOR_HOME to an existing local DeepTutor home.")
        if not workspace.strip():
            raise typer.BadParameter("Select an explicit workspace.")
        if any(
            not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", item) for item in notebook + notebook_content
        ):
            raise typer.BadParameter("Invalid notebook ID.")
        from mcp.server.fastmcp.exceptions import ToolError

        from deeptutor.app.mcp_server import LearningAccess, create_server, learning_scope

        access = LearningAccess(
            workspace_id="" if workspace == "general" else workspace,
            knowledge_bases=frozenset(kb),
            notebooks=frozenset(notebook),
            sessions=frozenset(session),
            notebook_contents=frozenset(notebook_content),
        )
        try:
            with learning_scope(access):
                pass
        except ToolError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from None
        create_server(access).run(transport="stdio")
