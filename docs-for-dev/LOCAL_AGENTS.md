# Local AI services

[Handbook](README.md) · [Agent setup](AGENT_SETUP.md) · [Claude model sync](CLAUDE_MODEL_SYNC.md)

## Connect an existing Codex login

Open **Settings → Quick setup** or **Language models** in the single-user
desktop app. Under **Use existing AI services on this computer**, review
the masked account, select a model and choose **Use existing login**. If
another model is active, **Set as default** switches chat and any background
tasks that inherit the chat model. Existing providers stay in the catalog.
**Disconnect** removes the selected model from DeepTutor. Change any pinned
tasks or fallback references first. Refresh after signing in or switching
workspaces in the original CLI. If Codex cannot verify the selected ChatGPT
workspace, DeepTutor retries the read once without refreshing the token. If
the check still fails, check connectivity and click **Refresh**. DeepTutor
will not guess the workspace or resend a prompt.

Discovery never edits a saved model. If the same model gains or loses
vision or reasoning options, choose **Update model capabilities** to sync
them. This keeps the model ID, custom name, manual vision override and
references. If the selected reasoning level is no longer available, the
provider default applies. Save one change at a time in Quick setup.

Desktop enables the feature for its own loopback backend. For a source
checkout, follow [Development](DEVELOPMENT.md) with a private runtime home.
Use these commands in separate terminals with authentication disabled.
Keep both listeners private and do not publish either through a proxy or tunnel.

```sh
# Terminal 1, from the checkout with the Python environment active
DEEPTUTOR_LOCAL_AGENTS=1 python -m deeptutor_cli.main serve --host 127.0.0.1 --port 8001

# Terminal 2, from web/
DEEPTUTOR_API_BASE_URL=http://127.0.0.1:8001 npm run dev -- --hostname 127.0.0.1 --port 3782
```

In PowerShell, set `$env:DEEPTUTOR_LOCAL_AGENTS = "1"` in the backend
terminal before running the Python command. Set
`$env:DEEPTUTOR_API_BASE_URL = "http://127.0.0.1:8001"` in the frontend
terminal before running npm. In CMD use `set "NAME=value"` for each variable.

The web port must match the backend's `FRONTEND_PORT` (default 3782).
The public launcher, multi-user mode, containers and remote servers are
outside this feature. Discovery checks the local administrator, peer, host,
frontend host and browser origin. An opted-in local backend also restricts
HTTP and WebSocket access to loopback. Anyone controlling the local machine
or its private frontend can use the selected subscription. Use a separate
authenticated deployment for shared machines.

## How a chat turn works

[Codex app-server](https://developers.openai.com/codex/app-server/) runs over
stdio in an empty temporary directory. The CLI owns the current login and its
normal authentication lifecycle. DeepTutor does not open credential files.
It checks the effective configuration, calls `account/read` with
`refreshToken=false`, pages through `model/list` and optionally reads
`account/rateLimits/read`. A successful check establishes eligibility for
selection. Only a real turn can establish that the provider will serve a model.

The model identifier includes a fingerprint of the CLI home, user ID
(email if the ID is unavailable) and ChatGPT workspace ID. Renaming a
workspace leaves the binding intact. Connections saved by the earlier
preview used a different fingerprint. Reconnect them in DeepTutor and
move any task or fallback references before removing the old entries.
There is no need to sign out of the CLI.

The fingerprint checks identity and cannot authenticate requests. DeepTutor follows
the current `CODEX_HOME` or default CLI profile. It does not search sibling
profiles. Each call rechecks the identity and catalog before sending input.
A changed login, unexpected provider or incompatible CLI requires review.
The separate DeepTutor OAuth store is untouched.

The [provider](../deeptutor/services/llm/provider_core/codex_cli_provider.py)
uses one ephemeral thread per request, replaying DeepTutor's selected history
and tool results. Editing or branching a conversation therefore cannot
resume a stale CLI thread. This trades some startup time and input tokens
for isolation. The CLI can apply its own global `AGENTS.md` or
`AGENTS.override.md` under its home directory. Project instructions, shell,
hooks, plugins, web search and configured MCP servers are disabled. The
provider requires an empty environment selection and a read-only sandbox
before starting a turn. Recent CLI versions expose the environment selection
through the experimental protocol. Older versions can fail this check.

- Native CLI tools receive no approvals. Some CLI versions still advertise
  a client-side question (`request_user_input`). A native request interrupts
  the turn. DeepTutor never answers it or forwards its arguments.
  For tool-enabled turns the model
  returns an answer and requests through `outputSchema`. Only the answer is
  streamed. DeepTutor checks the function names and dispatches arguments
  through its usual permission and validation path.
- A standalone JSON schema is forwarded directly. With tools enabled,
  the schema for the answer is supplied as instructions inside the tool
  protocol. JSON-object mode is also instruction-based.
- The adapter forwards advertised reasoning levels and inline PNG, JPEG,
  GIF and WebP images to vision models. Extract text from other attachments
  in DeepTutor. Remote image URLs and native file paths are rejected.
  The serialized `turn/start` request, including history and base64 data,
  is limited to 48 MiB. The reader allows the CLI to echo that input plus
  4 MiB of framing and metadata. Larger requests fail before transmission.
  Codex controls sampling, output length and its own context limits.
- Usage comes from the latest cumulative token event, including cached and
  reasoning counts when supplied. Remaining quota is never inferred from
  token totals. Cancellation interrupts the turn and closes the process tree.
  Progress for the active turn resets the idle timer without exposing
  private text. The full request still has a five-minute deadline.
  Where fallback is configured, a login or quota error can switch models
  before output starts. A partial answer is never continued by a fallback.

### Check the CLI tool declarations

With Codex CLI and the Python test dependencies installed, run
`DEEPTUTOR_TEST_CODEX_CLI=1 python -m pytest tests/services/llm/test_codex_cli_isolation.py`.
On Windows set `$env:DEEPTUTOR_TEST_CODEX_CLI = "1"` before running pytest.
The test uses an empty CLI home, a dummy credential and a loopback
WebSocket server. It inspects the actual tool declarations without
contacting a model service. Run it when adding support for a new CLI version.

## What discovery can verify

A **ready** service offers a main chat model through this connection. **Signed in**
reports the CLI's own login state and does not establish model entitlement.
**Installed** means the executable was found and login was not verified. A custom
credential, gateway or profile needs review in its original CLI. No scan sends a
prompt, starts a login, or logs a user out.

The table distinguishes discovery from routes already available in DeepTutor.
A connected agent handles delegated requests separately from the main chat
model. Its own permission settings still apply.

| Agent and reference | Automatic check | How to use it |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/app-server/) | App-server identity, ChatGPT plan, models and optional quota metadata | Select a discovered model for main chat. The separate Codex OAuth provider remains available. |
| [Claude Code](https://code.claude.com/docs/en/cli-reference) | Version and supported `claude auth status --json` | Review the existing Claude Code provider or connected agent. Discovery never imports or binds a Claude.ai login. |
| [Antigravity CLI](https://antigravity.google/docs/cli/reference/) | Version, then `agy login --status` only if local help advertises it | Use the connected agent and its `agy models` catalog. Older builds show installation only. |
| [Gemini CLI](https://geminicli.com/docs/get-started/authentication/) | Version | Google, API key and Vertex credentials differ. Configure a supported provider separately. |
| [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli) | Version | Use the existing Copilot provider login. A `gh` login alone cannot establish the CLI's selected account or entitlement. |
| [OpenCode](https://opencode.ai/docs/cli/commands) | Version | Use the connected agent and its model list. [Listing credentials can initialize plugins](https://github.com/anomalyco/opencode/blob/dev/packages/cli/src/commands/handlers/auth/shared.ts). |
| [Kimi Code CLI](https://moonshotai.github.io/kimi-cli/en/reference/kimi-info.html) | Version | Use the connected agent. `kimi info` reports protocol details only. |
| [Cursor Agent CLI](https://cursor.com/docs/cli/reference/parameters) | Version of `cursor-agent` | The generic `agent` name is ambiguous. No automatic account connection. |
| [Grok CLI](https://docs.grok.com/build/overview) | Help marker and version | The connected agent checks the required streaming flags separately. |
| [Qwen Code](https://github.com/QwenLM/qwen-code/blob/main/packages/cli/src/commands/auth.ts) | Version | Configure credentials in Qwen. Newer releases print a removal notice for `qwen auth status`. |
| [CodeBuddy](https://www.codebuddy.ai/docs/cli/cli-reference) | Version of `codebuddy` | Use the existing CodeBuddy provider. A standalone WorkBuddy installation does not establish a CLI login. |
| [MiMo Code](https://github.com/XiaomiMiMo/MiMo-Code) | Executable only | Use the connected agent. Some releases migrate a database even on the first version check. |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent/blob/main/apps/docs/content/en/user-guide/features/credential-pools.md) | Version | Use the local connected agent. Credential pools can contain several providers. |
| [OpenClaw](https://docs.openclaw.ai/cli/models) | Version | Use the connected agent. Model status can resolve secrets and live probes can consume credits. |
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/cli/README.md) | Help marker and version of `dsh` | Use the connected agent. Discovery does not start a profile. |
| [Pi Coding Agent](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/cli.md) | Help marker and version | Model listings alone cannot establish a login. No automatic account connection. |

Claude discovery uses the default `claude` command and checks the reported
authentication method and configuration directory. Explicit profile overrides,
tokens, API keys and third-party providers are treated as custom. Shell aliases
and alternative launchers are never enumerated or selected. Follow
[Anthropic's credential-use guidance](https://code.claude.com/docs/en/legal-and-compliance)
when configuring the existing adapter.

## Extending discovery

Register only fixed commands in [discovery.py](../deeptutor/services/local_agents/discovery.py).
Reuse [connected agent metadata](../deeptutor/services/subagent/registry.py) where
available. Give every new probe a non-inference test, reject ambiguous output,
and return only the fields the UI needs. Requests on one API event loop share
an in-progress scan. At most three probes run concurrently, with a 15-second
scan deadline before process cleanup. Refresh starts a new scan once the
previous one finishes.

[ACP](https://agentclientprotocol.com/protocol/v1/authentication#authentication-status)
allows a client to call `auth/status` only after the agent advertises
`agentCapabilities.auth.status`. The list of authentication methods alone
does not prove a login. DeepTutor already supports an
[explicitly configured ACP agent](../deeptutor/services/subagent/acp.py) for
delegated tasks. Discovery never starts an arbitrary configured command.
A future adapter would need a trusted executable, capability negotiation
and independent controls over the agent's native tools for main chat.
