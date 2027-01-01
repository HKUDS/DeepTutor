# Setup, Upgrades, Troubleshooting & Bug Triage

Authoritative deep references in `HKUDS/DeepTutor`: `docs-for-dev/AGENT_SETUP.md`, `docs-for-dev/MODULES.md`, and live self-hosting docs at https://deeptutor.info/docs/self-hosting/troubleshooting/.

---

## 1. Before Installing or Modifying Settings

Ask only for what is missing:
- **Install target**: existing checkout / existing `DEEPTUTOR_HOME`, Desktop app, full Web + CLI (`deeptutor[full]`), or CLI-only.
- **Model & credentials**: LLM provider, exact model ID, and **where the credential already lives** (environment variable name, private local file, local Ollama, or OAuth login — **never ask the user to paste raw API keys in chat**).
- **Optional features**: RAG knowledge bases (needs an embedding model) or web search (search provider key).

Reuse existing checkouts and `DEEPTUTOR_HOME`; never overwrite user data or local edits blindly.

---

## 2. Install & Upgrade Paths

Requirements: **Python 3.11–3.14**; **Node.js 22 LTS** if building/running the Web UI from source.

```bash
# Option A: Packaged 1.7.x modular release (recommended for end users)
python -m pip install "deeptutor[full]"          # Full Web app + CLI + feature modules
# (Bare `pip install deeptutor` or `deeptutor-cli` installs core CLI/SDK only: chat + ask_questions)

# Option B: Source checkout on dev (recommended for customization / secondary dev)
git clone --branch dev https://github.com/HKUDS/DeepTutor.git && cd DeepTutor
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements/full.txt
python -m pip install -e . --no-deps
(cd web && npm ci)            # Required for Web UI; skip for CLI-only

# Optional source extras (never install feature wheels on top of a source checkout)
python scripts/install_extras.py partners        # IM channel SDKs
python scripts/install_extras.py math-animator   # Manim (also needs system LaTeX + ffmpeg)
python scripts/install_extras.py dev             # Test & lint tooling
```

**Upgrading from `1.6.15` or earlier (`deeptutor-cli`):**
1. Stop DeepTutor and back up the runtime home (`data/user/`).
2. Uninstall the legacy package **first**: `python -m pip uninstall deeptutor-cli` (legacy wheels owned files that 1.7 core now owns).
3. Install `"deeptutor[full]"` in the same environment while keeping the exact same `DEEPTUTOR_HOME`.
4. Verify with `python -m pip check` and `deeptutor module list`.

---

## 3. Non-Interactive Configuration

Runtime settings live in `$DEEPTUTOR_HOME/data/user/settings/*.json` (project-root `.env` files are intentionally ignored).

```bash
export DEEPTUTOR_HOME="$PWD"                     # Or user's existing workspace path
deeptutor init --non-interactive                 # Initialize defaults without interactive prompts
deeptutor config providers                       # List supported provider IDs & API formats (JSON)
```

Create a setup JSON referencing **environment variable names** (`api_key_env`), never literal secrets:

```json
{
  "llm": {
    "provider": "openai",
    "model": "gpt-6-luna",
    "api_format": "openai_responses",
    "api_key_env": "OPENAI_API_KEY"
  },
  "embedding": {
    "provider": "openai",
    "model": "text-embedding-3-small",
    "api_key_env": "OPENAI_API_KEY",
    "dimension": 1536
  },
  "system": {
    "backend_port": 8001,
    "frontend_port": 3782
  }
}
```

```bash
deeptutor config apply setup.json --check        # Dry-run validation (no writes, no network)
deeptutor config apply setup.json
deeptutor config show                            # Verify resolved config (keys redacted)
```

- **Local Ollama**: `{"llm": {"provider": "ollama", "model": "<local-model>"}}`.
- **OAuth providers**: `deeptutor provider login openai-codex` (or `github-copilot`, `codebuddy`); let the user complete the browser/device flow.

---

## 4. Readiness Verification & Startup

```bash
python -m pip check
deeptutor module list                            # Check installed vs enabled vs ready separately
deeptutor doctor --format json                   # Local environment & config readiness
deeptutor doctor --online --format json          # Live LLM probe (makes a small billable call)

# Full Web + API launch (default backend :8001, frontend :3782)
deeptutor start --detach --no-browser
# Verify backend `/health/ready` and frontend response; stop with:
deeptutor stop
```

For CLI-only verification (when detached `deeptutor start` is **not** running on the same home):
```bash
deeptutor run chat "Reply with a short greeting." --format json
```

---

## 5. Troubleshooting & Bug Triage Workflow

When a user says **"DeepTutor isn't working"** or **"I hit a bug"**, follow this strict triage loop rather than guessing:

### Step 1 — Confirm Target Instance & Collect Minimal Evidence
Verify you are inspecting the exact same `DEEPTUTOR_HOME`, Python environment, and ports the user is running, then inspect:
1. `deeptutor config show` and `deeptutor module list`
2. `deeptutor doctor --format json` (and `--online` if LLM/network failure is suspected)
3. Runtime logs under `$DEEPTUTOR_HOME`:
   - `data/user/runtime/launcher.log` (startup, port binding, frontend/backend lifecycle)
   - `data/user/logs/deeptutor.jsonl` (structured turn, tool, provider, and storage errors)

### Step 2 — Rule Out High-Frequency Environment Traps First
| Symptom | Root cause & fix |
| :--- | :--- |
| `worker_lost` / `Turn event conflict` | Running `deeptutor run`/`chat` against a `DEEPTUTOR_HOME` already owned by a running `deeptutor start`. Stop the server or target another `--home`. |
| Capability or CLI command missing / unavailable | Owning feature module not installed or missing extras (`deeptutor module list`). Install `"deeptutor[full]"` or run `python scripts/install_extras.py <extra>`. |
| `.env` changes have no effect | DeepTutor reads `data/user/settings/*.json` (plus supported process env overrides), not `.env` files. Apply via Web Settings or `deeptutor config apply`. |
| RAG indexing / search fails after model change | Embedding `base_url` missing `/v1/embeddings` path, or embedding dimension changed on an existing KB (requires rebuilding the KB with user confirmation). |
| Web UI startup fails in source checkout | Node version mismatch (use Node.js 22 LTS) or missing `npm ci` in `web/`. |

Also check https://deeptutor.info/docs/self-hosting/troubleshooting/ for documented operational fixes.

### Step 3 — Confirmed Product Bug: Search Upstream, Report Cleanly, or Fix It
If configuration and modules are healthy and the logs/reproduction show a genuine defect in DeepTutor:
1. **Check if already reported or fixed on `dev`**:
   ```bash
   gh issue list --repo HKUDS/DeepTutor --state all --search "<error or symptom>"
   gh pr list --repo HKUDS/DeepTutor --state all --search "<error or symptom>"
   ```
2. **Prepare a high-signal bug report** (always redact keys, personal paths, and private documents):
   - DeepTutor version / git commit, OS, install mode (Desktop / PyPI / source), Python & Node versions
   - Exact capability / UI path / CLI command and minimal steps to reproduce
   - Relevant stack trace or JSONL log entry from `data/user/logs/deeptutor.jsonl`
3. **Want to patch it directly?** If the user wants you to fix the bug in source and submit a PR, load `.github/skills/code-contributor/SKILL.md` (`https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/code-contributor/SKILL.md`).
