# Extending, Integrating & Contributing to DeepTutor

Use this playbook whenever a user wants to **embed DeepTutor into another system**, **customize it with plugins/MCP**, **do secondary development on the codebase**, or **contribute changes back to `HKUDS/DeepTutor`**.

Start from `AGENTS.md` and `docs-for-dev/README.md` in a checkout (or https://deeptutor.info/docs/developers/ online).

---

## 1. Choose the Least-Invasive Extension Layer First

| Need | Recommended layer | Where to look |
| :--- | :--- | :--- |
| Automate study/research turns from another agent, script, or CI job | **CLI JSON mode** (`deeptutor run ... --format json`) | https://deeptutor.info/docs/developers/guides/agent-handoff/ |
| Embed DeepTutor turns/sessions/notebooks inside a Python service | **Python SDK** (`deeptutor.app.DeepTutorApp`) | `deeptutor/app/__init__.py`, `deeptutor/app/facade.py` |
| Build a custom frontend or streaming client | **Unified WebSocket `/ws` & HTTP API** | `deeptutor/api/routers/unified_ws.py`, `deeptutor serve` |
| Give DeepTutor external tools without editing DeepTutor code | **MCP servers or CLI apps** (config-only) | https://deeptutor.info/docs/customize/ (`mcp`, `cli-apps`) |
| Teach DeepTutor a new tutoring workflow or domain persona | **Custom `SKILL.md` playbook** | https://deeptutor.info/docs/customize/skills/ |
| Ship custom workers, HTTP routes, or UI pages outside core | **Third-party Plugin** | `docs-for-dev/PLUGINS.md`, `docs-for-dev/examples/learning_echo/`, `deeptutor plugin` |
| Add a new built-in Tool, Capability, IM Channel, Provider, Connector, or RAG engine | **Core source extension** | §3 below & `docs-for-dev/DEVELOPMENT.md` |

---

## 2. Programmatic Integration (Python SDK & Plugins CLI)

### Python SDK (`DeepTutorApp`)
```python
import asyncio
from deeptutor.app import DeepTutorApp, TurnRequest


async def main() -> None:
    app = DeepTutorApp()
    # Inspect registered capabilities and module readiness
    contracts = app.get_capability_contracts()
    # Start a durable turn through TurnApplicationService
    session, turn = await app.start_turn(
        TurnRequest(
            capability="chat",
            message="Summarize the spectral theorem in three bullets.",
        )
    )
    print(session["id"], turn["id"])


asyncio.run(main())
```

### Managing Third-Party Plugins via CLI
```bash
deeptutor plugin list                                # Registered tools & capabilities
deeptutor plugin info <name>                         # Schema & module availability
deeptutor plugin search "<query>"
deeptutor plugin install <source>
deeptutor plugin approve <plugin_id>
deeptutor plugin enable <plugin_id>
deeptutor plugin disable <plugin_id>
deeptutor plugin state
deeptutor plugin rollback <plugin_id>
deeptutor plugin uninstall <plugin_id>
```

---

## 3. Core Architecture & Secondary Development Map

### Architecture Invariants
```text
CLI / WebSocket (/ws) / Python SDK
        ↓
TurnApplicationService   (durable turn state, persistence, replay)
        ↓
TurnEngine → ChatOrchestrator (normalizes UnifiedContext, routes to Capability)
        ├── Level 1: ToolRegistry       (single-shot LLM tools; deeptutor/tools/builtin/)
        └── Level 2: CapabilityRegistry (multi-stage turn owners; deeptutor/capabilities/)
```

Key architectural rules when modifying source:
1. **Change behavior at its single owner** — never introduce parallel config loaders, path resolvers, or storage clients. Resolve workspace paths through account/workspace context, never hard-coded global paths.
2. **Converge capability results** — every capability finishes via `emit_capability_result()` (`deeptutor/agents/_shared/capability_result.py`) and declares i18n prompts/status copy in `deeptutor/capabilities/prompts/{en,zh}/<name>.yaml`.
3. **Respect modular boundaries** — capabilities and optional dependency groups are declared in `deeptutor/modules/manifests/*.json`. Regenerate derived files via their owning scripts rather than hand-editing generated artifacts.
4. **Translate user-facing UI copy** — frontend strings belong in `web/locales/*/app.json` via `t()` (`docs-for-dev/I18N.md`); never translate wire/protocol tokens.

### Where Each Extension Lives
| Extension target | Primary source locations | Authoritative guide |
| :--- | :--- | :--- |
| **Built-in Tool (Level 1)** | `deeptutor/tools/builtin/`, `deeptutor/agents/_shared/tool_composition.py` (`ToolMountFlags`) | `docs-for-dev/TOOLS_AND_CAPABILITIES.md` |
| **Capability (Level 2)** | `deeptutor/capabilities/`, `deeptutor/runtime/bootstrap/builtin_capabilities.py`, `deeptutor/modules/manifests/*.json` | `docs-for-dev/TOOLS_AND_CAPABILITIES.md`, `docs-for-dev/MODULES.md` |
| **Partner IM Channel** | `deeptutor/partners/channels/` (follow an existing channel + `registry.py`) | `docs/pages/en/docs/channels/schema.md` |
| **LLM / Embedding Provider** | `deeptutor/services/provider_registry.py`, `deeptutor/services/llm/` | `docs/pages/en/docs/get-started/providers.md` |
| **Subagent Connector** | `deeptutor/services/subagent/` (`registry.py` + `models.py`) | `AGENTS.md` |
| **RAG Pipeline** | `deeptutor/services/rag/pipelines/<engine>/` | `docs/pages/en/docs/customize/` |
| **Web UI & Desktop** | `web/` (Next.js / Node 22 LTS), `apps/desktop/` (keep macOS `arm64`, macOS `x64`, and Windows working) | `docs-for-dev/ARCHITECTURE.md`, `apps/desktop/README.md` |

### Local Verification Before Shipping Custom Changes
```bash
ruff check <changed_py_files>
ruff format --check <changed_py_files>
pytest <targeted_test_files> -q
(cd web && npm run check:fast)                       # If web/ changed
python3 -X utf8 docs/scripts/check_content.py        # If docs/pages/ or eduhub/ changed
```

---

## 4. Contributing Upstream to `HKUDS/DeepTutor`

If the user wants to contribute their work back to the open-source project:
1. Point them to https://deeptutor.info/contribute/ and `CONTRIBUTING.md` (all PRs target **`dev`**, never `main`; new features/integrations align on an issue with maintainers before large code changes).
2. Switch to the repository's dedicated contributor skill for the full step-by-step PR workflow:
   - **Code changes** (bug fixes, features, integrations) → read `.github/skills/code-contributor/SKILL.md` (`https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/code-contributor/SKILL.md`)
   - **Content changes** (Docs pages, Cookbook guides, EduHub skills) → read `.github/skills/content-contributor/SKILL.md` (`https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/content-contributor/SKILL.md`)
   - **Feishu open-source team members** (task claiming & `Open-Source Manager` bot commands) → pair with `.github/skills/team-contributor/SKILL.md` (`https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/team-contributor/SKILL.md`)
