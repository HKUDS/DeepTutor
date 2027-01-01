"""CLI entry point for the standalone ``deeptutor-cli`` package."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
import sys

import typer

from deeptutor.logging import configure_logging
from deeptutor.modules.catalog import manifests, module_enabled
from deeptutor.runtime.mode import RunMode, set_mode

from .chat import register as register_chat
from .common import OutputFormat, build_turn_request, console, maybe_run
from .config_cmd import register as register_config
from .doctor import register as register_doctor
from .init_cmd import register as register_init
from .module import register as register_module
from .plugin import register as register_plugin
from .provider_cmd import register as register_provider
from .session_cmd import register as register_session
from .skill import register as register_skill
from .workspace_cmd import register as register_workspace

set_mode(RunMode.CLI)
configure_logging(console_stream=sys.stderr)

app = typer.Typer(
    name="deeptutor",
    help="DeepTutor CLI – agent-first interface for capabilities, tools, and knowledge.",
    no_args_is_help=True,
    add_completion=False,
)

chat_app = typer.Typer(help="Interactive chat REPL.")
skill_app = typer.Typer(help="Manage skills and install from hubs (ClawHub, …).")
plugin_app = typer.Typer(help="List plugins.")
config_app = typer.Typer(help="Inspect and apply configuration.")
session_app = typer.Typer(help="Manage shared sessions.")
provider_app = typer.Typer(help="Manage provider OAuth login.")
workspace_app = typer.Typer(help="Manage the user content workspace.")

app.add_typer(chat_app, name="chat")
app.add_typer(skill_app, name="skill")
app.add_typer(skill_app, name="skills")  # alias: `deeptutor skills …`
app.add_typer(plugin_app, name="plugin")
app.add_typer(config_app, name="config")
app.add_typer(session_app, name="session")
app.add_typer(provider_app, name="provider")
app.add_typer(workspace_app, name="workspace")

register_chat(chat_app)
register_skill(skill_app)
register_plugin(plugin_app)
register_config(config_app)
register_session(session_app)
register_provider(provider_app)
register_workspace(workspace_app)
for owner, module in manifests().items():
    if not module_enabled(owner):
        continue
    for command in module["commands"]:
        group = typer.Typer(help=command["help"])
        module_path, attribute = command["register"].split(":", 1)
        getattr(import_module(module_path), attribute)(group)
        app.add_typer(group, name=command["name"])

register_doctor(app)
register_init(app)
module_app = typer.Typer(help="Install, remove and inspect optional modules.")
app.add_typer(module_app, name="module")
register_module(module_app)


@app.command("run")
def run_capability(
    capability: str = typer.Argument(
        ...,
        help=(
            "Capability name (e.g. chat, deep_solve, deep_question, "
            "deep_research, visualize, math_animator, mastery_path)."
        ),
    ),
    message: str = typer.Argument(..., help="Message to send."),
    session: str | None = typer.Option(None, "--session", help="Existing session id."),
    workspace: str | None = typer.Option(
        None, "--workspace", help="Registered workspace id; omit for default."
    ),
    tool: list[str] = typer.Option([], "--tool", "-t", help="Enabled tool(s)."),
    kb: list[str] = typer.Option([], "--kb", help="Knowledge base name."),
    notebook_ref: list[str] = typer.Option([], "--notebook-ref", help="Notebook references."),
    history_ref: list[str] = typer.Option([], "--history-ref", help="Referenced session ids."),
    language: str = typer.Option("en", "--language", "-l", help="Response language."),
    config: list[str] = typer.Option([], "--config", help="Capability config key=value."),
    config_json: str | None = typer.Option(
        None, "--config-json", help="Capability config as JSON."
    ),
    fmt: OutputFormat = typer.Option(
        OutputFormat.rich, "--format", "-f", help="Output format: rich | json."
    ),
    auto_route: bool = typer.Option(
        False,
        "--auto-route",
        help="Enable Auto routing for this invocation. Omitted Auto stays off.",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        help="Allow a confirmation-gated Auto mode such as Deep Research to start.",
    ),
) -> None:
    """Run any capability in a single turn (agent-first entry point)."""
    from deeptutor.app import DeepTutorApp

    from .common import run_turn_and_render

    request = build_turn_request(
        content=message,
        capability=capability,
        session_id=session,
        tools=tool,
        knowledge_bases=kb,
        language=language,
        config_items=config,
        config_json=config_json,
        notebook_refs=notebook_ref,
        history_refs=history_ref,
        auto_route=True if auto_route else None,
        allow_auto_route_confirm=yes,
    )
    client = DeepTutorApp(workspace_id=workspace) if workspace is not None else DeepTutorApp()
    result = maybe_run(run_turn_and_render(app=client, request=request, fmt=fmt))
    # A failed turn still streams to its end, so the exit code comes from its status.
    if result is not None and result[1]["status"] in {"failed", "cancelled"}:
        raise typer.Exit(code=1)


@app.command()
def start(
    home: Path | None = typer.Option(None, "--home", help="Runtime workspace root."),
    dev: bool = typer.Option(
        False,
        "--dev",
        help="Use the Next.js development server for frontend work.",
    ),
    detach: bool = typer.Option(
        False,
        "--detach",
        help="Run outside the current console; stop later with `deeptutor stop`.",
    ),
    open_browser: bool = typer.Option(
        True,
        "--open-browser/--no-browser",
        help="Open the frontend automatically after startup.",
    ),
) -> None:
    """Launch backend + frontend together. Source installs default to production."""
    from deeptutor.modules.catalog import require_module

    require_module("server")
    require_module("web")
    from deeptutor.runtime.launcher import start as start_web

    start_web(home=home, dev=dev, detach=detach, open_browser=open_browser)


@app.command()
def stop(
    home: Path | None = typer.Option(None, "--home", help="Runtime workspace root."),
) -> None:
    """Stop a DeepTutor launcher started with ``--detach``."""
    from deeptutor.runtime.launcher import stop as stop_web

    if not stop_web(home=home):
        raise typer.Exit(code=1)


if sys.platform == "win32":

    def _wait_for_desktop_exit(control_fd: int) -> None:
        import _thread
        import _winapi
        import msvcrt
        import os
        import time

        pipe = msvcrt.get_osfhandle(control_fd)
        try:
            while True:
                # A pending read on idle stdin can hang Windows native module loads.
                if _winapi.PeekNamedPipe(pipe)[0]:
                    os.read(control_fd, 1)
                else:
                    time.sleep(0.25)
        except BrokenPipeError:
            _thread.interrupt_main()


@app.command()
def serve(
    host: str = typer.Option("0.0.0.0", help="Bind address."),
    port: int | None = typer.Option(None, help="Port number."),
    reload: bool = typer.Option(False, help="Enable auto-reload for development."),
) -> None:
    """Start the DeepTutor API server."""
    import asyncio
    import os
    import sys

    from deeptutor.modules.catalog import require_module

    require_module("server")
    set_mode(RunMode.SERVER)
    if port is None:
        from deeptutor.services.setup import get_backend_port

        port = get_backend_port()

    # Windows: uvicorn defaults to SelectorEventLoop which does not support
    # asyncio.create_subprocess_exec.  Switch to ProactorEventLoop so that
    # child-process APIs (used by Math Animator renderer, etc.) work correctly.
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    try:
        import uvicorn
    except ImportError:
        console.print(
            "[bold red]Error:[/] API server dependencies not installed.\n"
            "Run: deeptutor module install server"
        )
        raise typer.Exit(code=1)

    from deeptutor.services.config import (
        HTTP_KEEP_ALIVE_TIMEOUT,
        get_ws_max_size,
        load_system_settings,
    )

    backend_workers = max(1, int(load_system_settings().get("backend_workers") or 1))
    if reload and backend_workers > 1:
        console.print("[bold red]Error:[/] --reload cannot be used when backend_workers > 1.")
        raise typer.Exit(code=2)

    if (
        sys.platform == "win32"
        and os.environ.pop("DEEPTUTOR_DESKTOP_STOP_ON_STDIN_CLOSE", "") == "1"
    ):
        import threading

        threading.Thread(
            target=_wait_for_desktop_exit, args=(sys.stdin.fileno(),), daemon=True
        ).start()

    # ws_max_size tracks the configured chat-attachment total so base64
    # uploads fit in one WS frame (uvicorn defaults to 16MB).
    uvicorn.run(
        "deeptutor.api.main:app",
        host=host,
        port=port,
        reload=reload,
        workers=backend_workers,
        reload_excludes=["web/*", "data/*"] if reload else None,
        # Keep request.client tied to the actual peer; XFF is client-controlled
        # unless the deployment explicitly provides a trusted proxy.
        proxy_headers=False,
        ws_max_size=get_ws_max_size(),
        timeout_keep_alive=HTTP_KEEP_ALIVE_TIMEOUT,
        timeout_graceful_shutdown=1,
    )


def main() -> None:
    # Piped or redirected output on Windows uses the ANSI code page, and a
    # character outside it (an emoji in a model reply, CJK text on cp1252)
    # raised UnicodeEncodeError and aborted the command with exit code 1.
    # Replace such characters instead, as `deeptutor start` already does (#702).
    from deeptutor.utils.console_encoding import relax_console_encoding

    relax_console_encoding()
    app()


if __name__ == "__main__":
    main()
