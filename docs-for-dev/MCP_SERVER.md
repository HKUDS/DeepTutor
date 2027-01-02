# External learning MCP server (preview)

DeepTutor normally acts as an MCP **client**. This opt-in command acts as a
local MCP **server** for read-only learning resources. It uses the same local
runtime profile and workspace services as the CLI, and does not start turns.

## Start from a local MCP client

Use a source or installed DeepTutor environment containing the knowledge,
notebook and LlamaIndex modules if you need those tools. Set
`DEEPTUTOR_HOME` to an existing initialized single-user runtime home; no
authentication-enabled or PocketBase profile is supported. Discover IDs using
the existing DeepTutor CLI or workspace UI. The special workspace `general`
selects the default workspace.

The server uses the official Python MCP SDK and standard JSON-RPC over stdio,
including protocol negotiation, tool discovery, input and output schemas,
read-only annotations, and text content alongside structured results. No
client-specific adapter is required. A client must still explicitly register
and launch the server; MCP does not automatically discover local processes.

### Claude Desktop and JSON-configured clients

Configure your local MCP client's stdio server entry, for example:

```json
{
  "mcpServers": {
    "deeptutor": {
      "command": "/absolute/path/to/deeptutor",
      "args": [
        "mcp", "serve", "--workspace", "general",
        "--kb", "My textbooks",
        "--notebook-content", "notebook-id",
        "--session", "session-id"
      ],
      "env": {
        "DEEPTUTOR_HOME": "/absolute/path/to/your/deeptutor-home"
      }
    }
  }
}
```

Claude Desktop uses the corresponding `mcpServers` entry in
`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS
(or the file opened from its Developer settings). Merge the entry into the
existing configuration rather than replacing other servers, then restart the
client.

### Codex

Use the CLI to add the same stdio server to Codex:

```sh
codex mcp add deeptutor --env DEEPTUTOR_HOME=/absolute/path/to/deeptutor-home -- \
  /absolute/path/to/deeptutor mcp serve --workspace general --kb "My textbooks"
```

Or add the equivalent entry to the Codex MCP configuration:

```toml
[mcp_servers.deeptutor]
command = "/absolute/path/to/deeptutor"
args = ["mcp", "serve", "--workspace", "general", "--kb", "My textbooks"]

[mcp_servers.deeptutor.env]
DEEPTUTOR_HOME = "/absolute/path/to/deeptutor-home"
```

For a source checkout without an installed entry point, use the absolute path
to the configured Python interpreter as the command, prepend
`-m deeptutor_cli.main` to the arguments, and set `PYTHONPATH` to the source
checkout's absolute path. A packaged installation does not need this setting.

### Installation channels

Use a DeepTutor version that includes the MCP server feature. Older published
releases do not have the command automatically.

- **PyPI:** use the `deeptutor` entry point from the installed environment.
  The core package can discover capabilities and shared sessions; install and
  enable the knowledge and notebook modules for their corresponding tools.
  Missing modules return empty inventories or a tool error, not another
  workspace's data.
- **Source checkout:** use its configured interpreter and set `PYTHONPATH`
  to the checkout as described above.
- **Desktop:** use the active bundled runtime's absolute `python/bin/python`
  (on Windows, its Python executable), set `PYTHONPATH` to that runtime's
  `core` directory and `DEEPTUTOR_HOME` to the selected Desktop data home.
  Launch `-m deeptutor_cli.main mcp serve ...` rather than launching the
  Electron application. Recheck the runtime path after Desktop updates.
- **Docker:** use the running single-user DeepTutor container and its existing
  data mount. Configure the client to launch a non-TTY stdio process, for
  example:

  ```sh
  docker exec -i --user deeptutor -e DEEPTUTOR_HOME=/app CONTAINER_NAME \
    python -m deeptutor_cli.main mcp serve --workspace general --kb "My textbooks"
  ```

  Use the actual service user and runtime home if they differ. Do not use
  `-t`, expose a new port, or change the container's authentication settings
  to make MCP work. Authenticated/shared server profiles are not supported.

### Resource sharing

Repeat each share option for additional resources; omit it to share none of
that type. `--notebook` grants metadata only; `--notebook-content` separately
grants the notebook's text records as well as its metadata. Stop or restart the MCP process to revoke or change its selection.
Only launch from an MCP client you trust: it and its model provider may receive
the returned learning content. Do not share sensitive conversations or notes.
No credential, configuration, arbitrary command, file or generic tool access
is exposed.

## Tools

- `list_capabilities`: available capability metadata, not an execution API.
- `list_knowledge_bases`: explicitly shared workspace-local LlamaIndex KBs.
- `list_documents`: paginated document names relative to the shared knowledge
  base and sizes, not arbitrary local paths.
- `search_knowledge`: bounded excerpts with title, basename, page and chunk ID.
  Uses the KB's existing configured embedding/retrieval pipeline; an external
  embedding provider may receive the query and reranking may use its
  configured service. No query rewrite, agent loop, or learning-memory trace.
  Search is restricted to managed local index content. Redirected directories
  and connected or other RAG backends are not supported in this preview.
- `fetch_knowledge_source`: paginated indexed text by the chunk ID returned
  by search; no file path is accepted. A stale/non-indexed chunk may require
  searching again. This does not make a new model or embedding request.
- `list_notebooks`: explicitly shared notebook metadata.
- `get_notebook`: paginated text records only for notebooks explicitly shared
  with `--notebook-content`; internal record metadata and attachments are excluded.
- `list_learning_sessions`: paginated IDs and titles of explicitly shared
  sessions, excluding archived or deleted sessions.
- `get_learning_session`: paginated user and assistant text, excluding tool
  events, attachments, preferences and other message metadata; archived and deleted
  sessions are excluded. Long individual text fields are truncated.

All tools are marked read-only; underlying local storage services may perform
normal cache/index initialization or maintenance. No learning content is
created, edited, or deleted by the MCP interface. The session and notebook
IDs must be explicitly granted at process launch and the workspace is not a
tool argument. Knowledge selection additionally respects workspace visibility.
Knowledge directory and session database paths must remain inside the selected
workspace; redirected paths are rejected.

This preview supports stdio only; it does not listen on a port or connect
ChatGPT's cloud environment to a local machine. A remote ChatGPT integration
requires a separate authenticated transport and resource-consent design.
Do not expose the stdio process through an unauthenticated network proxy.

## Future work

Executing learning capabilities (solving problems, generating questions,
research and visualization) is intentionally outside this read-only preview.
A later contribution could design authenticated task submission, resource and
model-cost consent, durable task status, result retrieval, and cancellation.
Remote ChatGPT integration also requires its own authenticated transport
and authorization design.
