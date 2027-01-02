# Local Data Persistence

[Handbook](README.md) · [Workspaces](workspaces.md) · [Containers](CONTAINERIZATION.md)

DeepTutor's default installation does not require PostgreSQL, MySQL, or another
database server. Back up the runtime home's `data/` directory and any Content
Workspaces stored outside it. Some state is stored in SQLite, while settings,
generated artifacts, knowledge-base indexes, caches, and imported source files
remain ordinary files.

## Where Data Lives

The runtime home is the directory from which you start DeepTutor. Set
`DEEPTUTOR_HOME` or pass `deeptutor start --home` / `deeptutor init --home` to
choose another directory. In the published container, the same tree is mounted
at `/app/data`.

The default admin scope uses this layout:

| Path | Contents |
| --- | --- |
| `data/user/settings/` | JSON/YAML settings and provider credentials |
| `data/user/chat_history.db` | SQLite sessions, messages, turns, question-bank entries, and practice data |
| `data/user/.runtime/` | Private runtime state such as `workspaces.sqlite3` |
| `data/user/workspace/` | Default Content Workspace and generated artifacts |
| `data/user/workspace/notebook/` | Favorite collections and their index as JSON files (legacy directory name) |
| `data/user/workspace/co-writer/documents/doc_<id>/manifest.json` | Authored note pages, blocks, revisions, and page metadata |
| `data/user/logs/` | Application logs |
| `data/knowledge_bases/` | Knowledge-base indexes and versioned source data |
| `data/parse_cache/` | Shared document-parse cache |
| `data/users/<user-id>/` | Per-user workspace roots when local multi-user auth is enabled |
| `data/partners/<partner-id>/` | Synthetic Partner workspaces |
| `data/system/` | Accounts, grants, audit records, indexes, and owner credentials |

### Multi-user workspace ownership

Single-user installations keep the existing `data/user/` layout. With local
accounts, the first administrator retains this workspace. Other administrators
and ordinary users keep individual roots under `data/users/<user-id>/` across
role changes. The model catalog remains a deployment setting.

The first account-store load records the owner in
`data/system/auth/primary_workspace_owner.json`. For an existing deployment,
the configured bootstrap account takes precedence, followed by the first
record in registration order. If accounts were removed or reordered before
upgrade, verify that order against your records before starting the new
version. Back up the account store and owner marker together. No historical
files are copied into other administrators’ private workspaces. Demoting the
original administrator switches that user to a personal root. Restoring their
admin role restores access to the historical root. Deleting the original
account does not transfer the historical root to its replacement.

A selected Content Workspace can be outside `data/user`. In that case its
private learning state is under `<workspace>/.deeptutor/data/`, while account
settings, credentials, Memory, and workspace registrations remain in the
runtime home. Check **Settings → Workspaces** for each account's workspace
paths. `deeptutor workspace show` prints only the CLI's active workspace path.

Favorites and authored notes are separate stores. The legacy `notebook_entries`
SQLite table holds question-bank entries; it is not the storage for authored
note blocks or favorite collections. In a selected external workspace, those
file-based stores live under its private `.deeptutor/data/user/workspace/` tree,
using the same `notebook/` and `co-writer/documents/` subdirectories. Back up
the full workspace, including hidden `.deeptutor` files, to preserve both the
learning records and the note/favorite content.

### Linked-folder and MarginNote path allowlists

Two path-confined features read optional allowlists from the backend process
environment. Both lists use the platform path separator (`:` on Linux/macOS,
`;` on Windows); entries are resolved before comparison, so symlinks cannot
escape a configured root.

- **Linked folders** (`POST /api/knowledge-bases/{kb}/link-folder` and
  `sync-folder`): allowed roots come from `DEEPTUTOR_LINKED_FOLDER_ROOTS`.
  When the variable is set, every link and every sync must resolve under one
  of its roots — including admin accounts. When it is unset, a single-user
  (`AUTH_ENABLED=false`) deployment keeps the previous behavior and may link
  any local directory; a multi-user deployment refuses linked folders until
  the variable is set. Upgrading a multi-user deployment that already has
  linked folders therefore requires setting
  `DEEPTUTOR_LINKED_FOLDER_ROOTS` to their parent roots and restarting the
  backend (for example
  `DEEPTUTOR_LINKED_FOLDER_ROOTS=/srv/knowledge:/mnt/shared`), or existing
  links stop syncing with a 400 policy error. This is a breaking change for
  those deployments.
- **MarginNote 4 libraries**: the managed
  `data/.../marginnote4/<kb-name>.db` store is always allowed. A knowledge
  base that pins a `db_path` elsewhere must keep it under a directory named in
  `DEEPTUTOR_MARGINNOTE_DB_ROOTS` (or use the managed location). The check
  runs at knowledge-base registration, path resolution, use, and deletion of
  the pinned store. Upgrading a deployment with an existing external pin
  requires adding its parent directory to
  `DEEPTUTOR_MARGINNOTE_DB_ROOTS` and restarting the backend, otherwise the
  library reports a validation error naming the variable.

Both variables are read directly from the backend environment (pass them to
the backend process or container, and mount the referenced directories where
applicable).

## Database Support

SQLite is the supported local backend. There is no supported PostgreSQL or
MySQL connection setting; setting `DATABASE_URL` or a similar environment
variable does not redirect DeepTutor storage.

PocketBase is an optional integration configured through
`data/user/settings/integrations.json`. It stores supported session collections
in PocketBase, but it is not a PostgreSQL adapter and does not move all runtime
state into PocketBase. Settings, credentials, knowledge-base indexes, parse
caches, logs, and workspace artifacts remain in the runtime tree. Current
PocketBase mode is single-user; leave `integrations.pocketbase_url` blank for
the supported local multi-user JSON/SQLite layout.

## Inspecting and Backing Up State

From your runtime home, after DeepTutor has created data, list the SQLite
databases in the private runtime tree:

```bash
find data -type f \( -name '*.db' -o -name '*.sqlite3' \) -print
```

To inspect the CLI's active workspace, run the following commands. For other
workspaces, replace the first line with `workspace="/path/to/workspace"`.

```bash
workspace="$(deeptutor workspace show | sed -n 's/^Path: //p')"
if [ -d "$workspace/.deeptutor/data" ]; then
  find "$workspace/.deeptutor/data" -type f \
    \( -name '*.db' -o -name '*.sqlite3' \) -print
fi
```

Stop DeepTutor and any Partner processes before copying `data` or a workspace.
SQLite may have live write-ahead log files, so copying only `.db` files while
the app runs can lose recent transactions. Back up the complete runtime-home
`data` directory plus each separately configured Content Workspace. Treat every
copy as sensitive because it can contain credentials, private conversation
text, and uploaded learning material.

## Moving Data Between Deployments

These steps cover moving the default workspaces between deployments of the
same version. Copy any external workspace folders separately, including
`.deeptutor/`. Check their registered paths on the target before using them
(see step 4).

Default runtime home of the desktop app on macOS:
`~/Library/Application Support/Open DeepTutor/workspace/data`.

1. **Stop the source and the target.** SQLite write-ahead log files make a copy
   of a running instance unreliable (see the previous section).

2. **Copy the whole `data/` tree**, including hidden directories such as
   `data/user/.runtime/`, and every top-level directory (`knowledge_bases/`,
   `memory/`, `partners/`, `system/`, and so on), not only `user/`. From a Docker
   named volume:

   ```bash
   mkdir export
   docker run --rm -v <volume>:/data -v "$PWD/export":/out alpine \
     sh -c "cp -a /data/. /out/"
   ```

   A container can mount a different volume than the one you expect (for
   example one created by Compose). Check `docker ps -a` and compare the volume
   sizes before exporting.

3. **Back up the target's existing `data/`**, and set aside the target's own
   copies of the environment-specific files listed in step 4. Remove stale
   `chat_history.db-wal`, `chat_history.db-shm`, `usage.sqlite3-wal` and
   `usage.sqlite3-shm` files from the target, then copy the exported tree over
   it, preserving hidden files (for example `rsync -a export/ "<target>/data/"`).

4. **Keep the target's environment-specific files.** Put the target's own
   copies back after the copy (or exclude them from it):
   - `data/user/settings/system.json` holds ports, CORS and SSL options that
     may not suit the new environment.
   - `data/user/.runtime/workspaces.sqlite3` registers each workspace with an
     absolute `path`. A registry copied from a container lists `/app/data/...`
     paths, which do not exist on the host; the desktop app then fails to start
     new conversations with "The selected workspace folder does not exist."
     Workspace IDs for the default workspaces are the same in both
     deployments, so the target's registry keeps pointing at the copied
     `data/user/workspaces/ws_*` directories.

5. **Start the target** and confirm that sessions, knowledge bases and a model
   response work, and that you can start a new conversation.

Treat every copy as sensitive: it contains provider credentials and private
conversation text, so delete exports once the migration is confirmed.

Verified: published container (named volume, image 1.7.4) → Open DeepTutor
1.7.4 desktop app on macOS (Apple Silicon), with the two default workspaces.
Not verified: other platforms, migrating between releases, or workspaces
registered beyond the defaults (their registry entries are not carried over
when the target's registry is kept).

## Implementation and verification

- [deeptutor/runtime/home.py](../deeptutor/runtime/home.py)
- [deeptutor/services/path_service.py](../deeptutor/services/path_service.py)
- [deeptutor/services/workspace/context.py](../deeptutor/services/workspace/context.py)
