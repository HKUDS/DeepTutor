"""Check the base installation in fresh Python processes."""

import subprocess
import sys

CHECKS = (
    "from deeptutor.runtime.orchestrator import ChatOrchestrator; print('Orchestrator imports OK')",
    "from deeptutor.runtime.registry.tool_registry import get_tool_registry; "
    "print('Tool registry imports OK')",
    "from deeptutor.runtime.registry.capability_registry import get_capability_registry; "
    "print('Capability registry imports OK')",
    "from deeptutor.services.config.runtime_settings import RuntimeSettingsService; "
    "print('RuntimeSettingsService imports OK')",
    "from deeptutor.api.routers.unified_ws import unified_websocket; print('Unified WS imports OK')",
    "from deeptutor.services.prompt.manager import PromptManager; print('Prompt manager imports OK')",
    "from deeptutor.logging import configure_logging, bind_log_context, capture_process_logs, "
    "ProcessLogEvent; print('Logging imports OK')",
    "import sys; import deeptutor.runtime.registry.tool_registry; "
    "assert 'deeptutor.agents.chat.agentic_pipeline' not in sys.modules; "
    "print('Tool implementations stay cold')",
    "from deeptutor.runtime.isolated_worker import run_in_isolated_process_sync; "
    "assert run_in_isolated_process_sync('operator:add', 20, 22, timeout=15) == 42; "
    "print('Isolated worker protocol OK')",
)


def main() -> None:
    print(f"Testing with Python {sys.version.split()[0]}", flush=True)
    for check in CHECKS:
        subprocess.run([sys.executable, "-c", check], check=True)


if __name__ == "__main__":
    main()
