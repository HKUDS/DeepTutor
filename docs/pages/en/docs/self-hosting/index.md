---
title: Runtime home & configuration
description: Where self-hosted DeepTutor stores settings, workspaces, and account data—and which JSON files and setup keys control a deployment.
quadrant: reference
---

Every installation path lands in the same **runtime home** layout. Settings live in `data/user/settings/` under the directory you launch from, or under `DEEPTUTOR_HOME` / `deeptutor start --home` when you set one explicitly. Knowledge bases, memory, Partner runtime state, multi-user accounts, and audit logs live under that same `data/` tree—persist it along with any separately configured content-workspace folders.

The runtime home is the deployment storage root, separate from the subject workspaces you switch inside the app: **Chat**, **Learning**, **Resources**, and the workspace **Task Board** follow the active workspace, while **Partners**, **Calendar**, **Personalization**, and **Apps and extensions** stay with the account.

## Choose a deployment path

| Path | Best for | Guide |
| --- | --- | --- |
| **Docker** | Single published container with persistent volumes and reverse proxy | [Docker deployment & operations](/docs/self-hosting/docker/) |
| **PyPI** | Published modular 1.7+ Python packages (`deeptutor[full]`) | [Install from PyPI](/docs/self-hosting/pypi/) |
| **From Source** | Current `dev` checkout, local development, and hot reload | [Install from Source](/docs/self-hosting/source/) |
| **CLI Only** | Headless servers and agent harnesses without the Web UI | [CLI-Only install](/docs/self-hosting/cli-only/) |
| **Multi-User** | Team or classroom hosting with accounts, roles, and policies | [Multi-user deployment](/docs/self-hosting/multi-user/) |
| **Desktop** | Single-user macOS, Windows, or Linux app with bundled runtimes | [Desktop quickstart](/docs/get-started/desktop/) |

## Settings JSON files

DeepTutor reads runtime configuration from `data/user/settings/*.json` (project-root `.env` files are intentionally ignored; process environment variables override only startup flags such as ports, and `.env.example` is strictly for Podman host-port mappings). You can edit these values visually in [Settings](/docs/self-hosting/settings/).

| File | What it holds |
| --- | --- |
| `interface.json` | Personal interface choices, including language and theme. |
| `system.json` | Ports and the server-side API base. `next_public_api_base` is the address the frontend server uses to reach the backend; `cors_origins` lists allowed origins when auth is on. |
| `document_parsing.json` | The document parsing engine. |
| `model_catalog.json` | Provider profiles and the selected models. |
| `auth.json` | Multi-user authentication (`enabled`, `token_expire_hours`, `cookie_secure`—see [Multi-user](/docs/self-hosting/multi-user/)). |

## Keys the `setup` capability may write

These rows from `deeptutor/services/config/settings_spec.py` list the exact knobs the conversational `setup` capability is permitted to update (secrets are never written here; credentials always use the dedicated Settings form):

| Key | Area | Scope | Effect |
| --- | --- | --- | --- |
| `interface.language` | interface | personal | instant |
| `interface.response_language` | interface | personal | instant |
| `interface.theme` | interface | personal | instant |
| `document_parsing.engine` | parsing | global | instant; already parsed documents keep their text until re-upload |
| `catalog.llm` | models | global | instant, after a connectivity probe |
| `catalog.embedding` | models | global | reindex, after a connectivity probe |
| `catalog.search` | models | global | instant |
| `web_fetch.backend` | models | global | instant |

Personal rows live in the caller's own `interface.json`; global rows live in shared deployment settings and require administrator privileges.
