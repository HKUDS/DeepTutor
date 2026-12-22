---
name: deeptutor
description: >-
  Official all-in-one DeepTutor skill: help users get better results with
  DeepTutor (study workflows, 11 capabilities, Docs and Cookbook on
  deeptutor.info), install, configure, troubleshoot errors and triage bugs,
  build and evaluate RAG knowledge bases, discover and install EduHub skills
  (via CLI, deeptutor.info/eduhub, or HKUDS/DeepTutor), configure IM Partners,
  extend DeepTutor (Python SDK, WebSocket, plugins, tools, capabilities), and
  contribute back to the open-source project.
---

# DeepTutor Official Skill

> Turn your AI agent into an all-in-one DeepTutor copilot — covering **better daily learning & usage**, **setup & bug diagnosis**, **RAG / EduHub / IM Partners**, and **secondary development & open-source contribution**.

DeepTutor is an **agent-native** learning platform available across **Desktop**, **Web UI**, **CLI**, and **Python SDK**. Every turn flows through a shared durable runtime (`TurnApplicationService` → `TurnEngine`) to **Capabilities** (multi-stage learning pipelines) and **Tools** (on-demand actions).

---

## 1. Official Knowledge Sources (Consult Proactively)

When advising a user on features, workflows, UI behavior, or study recipes, combine local inspection with DeepTutor's official public resources (available in 12 locales on the live site, e.g. `/zh-cn/`, and mirrored in `HKUDS/DeepTutor`):

| Resource | Live URL | Path in `HKUDS/DeepTutor` | When to check it |
| :--- | :--- | :--- | :--- |
| **Docs** | https://deeptutor.info/docs/ | `docs/pages/<locale>/docs/` | Feature guides, workspace modes, providers, IM channels, self-hosting, developer reference |
| **Cookbook (User Manual)** | https://deeptutor.info/manual/ | `docs/pages/<locale>/manual/<audience>/` | Practical, scenario-driven study playbooks by audience (`kindergarten`, `primary`, `middle-school`, `high-school`, `university`, `researchers`, `lifelong`) |
| **EduHub (Skills Catalog)** | https://deeptutor.info/eduhub/ | `eduhub/skills/<owner>/<skill-name>/` | Discover, inspect, or import reusable `SKILL.md` learning playbooks (`SKILL.md` + `eduhub.json`) |
| **Contribute Hub** | https://deeptutor.info/contribute/ | `.github/skills/` & `CONTRIBUTING.md` | Contribute code, Docs, Cookbook guides, or publish new EduHub skills |
| **Developer Handbook** | https://github.com/HKUDS/DeepTutor/tree/dev/docs-for-dev | `docs-for-dev/README.md` | Authoritative setup, architecture, module, plugin, i18n, and testing contracts |

---

## 2. Intent Router — Load the Right Reference Playbook

First identify what the user actually needs, then read the matching reference guide before acting.

*(Resolution order: read `./references/<file>` relative to this `SKILL.md`; in a repo checkout, read `plugins/deeptutor/skills/deeptutor/references/<file>`; if `SKILL.md` was loaded standalone without sibling files, fetch `https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/plugins/deeptutor/skills/deeptutor/references/<file>`.)*

| User goal | Reference playbook to read | What it covers |
| :--- | :--- | :--- |
| **Install, configure, upgrade, fix an error, or report a bug** | `references/setup-and-bugs.md` | `pip` (`1.7.x` modular) / source / Desktop setup, `DEEPTUTOR_HOME`, `config apply` (`api_key_env`), OAuth login, `1.6.x → 1.7.x` migration, `doctor` diagnostics, log triage, and bug reporting |
| **Use DeepTutor better (study advice, Web/Desktop tips, or CLI automation)** | `references/using-deeptutor.md` | Goal-to-capability study recipes, Cookbook usage, all 11 capabilities & `--config` options, 8 toggleable tools, multi-turn `--session` chaining, and `--format json` |
| **Build RAG knowledge bases, find EduHub skills, or set up IM Partners** | `references/knowledge-and-companions.md` | Embedding config, KB ingestion/sync/hybrid search, `kb eval` RAG benchmarking, browsing EduHub via CLI / site / GitHub repo, IM Partners, memory, notebooks, and books |
| **Customize, integrate, or do secondary development on DeepTutor** | `references/extending-deeptutor.md` | Python `DeepTutorApp` SDK, WebSocket `/ws`, MCP & CLI app mounts, standalone plugins, adding core Tools / Capabilities / Channels / Providers / RAG engines |

---

## 3. Core Operating Guardrails

1. **Consistent `DEEPTUTOR_HOME` & secret hygiene**: keep `DEEPTUTOR_HOME` consistent across commands; reuse existing checkouts and preserve user data. Never put literal API keys in setup JSON (`api_key_env` only) and never print secrets.
2. **Avoid concurrent home lock conflicts**: do not run CLI turns (`deeptutor run` / `deeptutor chat`) against the same `DEEPTUTOR_HOME` while a detached `deeptutor start` owns it (causes turn event conflict / `worker_lost`). Either interact through the running server/UI, stop the detached instance first, or use a separate `--home`.
3. **Verify readiness, don't assume**: saving `data/user/settings/*.json` is not proof of readiness. Confirm with `deeptutor module list` and `deeptutor doctor --format json` (plus `deeptutor doctor --online --format json` when live LLM verification is appropriate).

---

## 4. Essential CLI Quick Reference

Core provides `chat`, `ask_questions`, CLI, and SDK; other capabilities and resource commands require their owning modules (`pip install "deeptutor[full]"` or source `requirements/full.txt`). Inspect live availability with `deeptutor module list` and `deeptutor plugin list`.

```bash
# Readiness, setup & service lifecycle
deeptutor init [--cli] [--home <path>] [--non-interactive]
deeptutor config show [--home <path>]
deeptutor config apply setup.json [--check] [--home <path>]
deeptutor module list
deeptutor plugin list
deeptutor doctor [--online] [--format json]
deeptutor start [--home <path>] [--detach] [--no-browser]
deeptutor stop [--home <path>]
deeptutor serve [--host 0.0.0.0] [--port 8001]

# Learning turns & interactive REPL
deeptutor chat [--capability <name>] [--kb <name>] [--tool <name>]
deeptutor run chat "Explain Fourier transform"
deeptutor run deep_solve "Solve x^2 = 4" --kb textbook
deeptutor run deep_question "Linear algebra" --kb textbook --config num_questions=5
deeptutor run deep_research "Attention mechanisms" --kb papers --config mode=report --config depth=standard
deeptutor run visualize "Plot the unit circle"

# Knowledge bases, EduHub skills, Partners & workspace assets
deeptutor kb list [--format rich|json]
deeptutor kb create <name> --doc file.pdf            # or --docs-dir ./folder
deeptutor kb search <name> "query" [--mode hybrid] [--format rich|json]
deeptutor kb eval <name> --dataset qa.jsonl [--top-k 5] [--save report.json]
deeptutor skill search "flashcards"                  # defaults to EduHub (--hub clawhub for ClawHub)
deeptutor skill install <slug>
deeptutor skill list
deeptutor partner list
deeptutor session list [--limit 20]
deeptutor notebook list
deeptutor memory show [L3|L2|<doc>]
deeptutor book list
```

---

## 5. Contributing Back to Open-Source DeepTutor

Whenever a user wants to **fix a bug they hit**, **contribute a new feature or ecosystem integration**, **write or translate Docs / Cookbook guides**, or **publish a skill to EduHub**, guide them through the official contribution entry at https://deeptutor.info/contribute/ and load the dedicated contributor skill from `HKUDS/DeepTutor` (all PRs target `dev`, never `main`):

- **Contributing code** (bug fixes, features, channels, providers, connectors, RAG engines, plugins, UI locales):
  - Local repo: `.github/skills/code-contributor/SKILL.md`
  - Online raw: `https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/code-contributor/SKILL.md`
- **Contributing content** (Docs pages, Cookbook guides, or EduHub community skills):
  - Local repo: `.github/skills/content-contributor/SKILL.md`
  - Online raw: `https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/content-contributor/SKILL.md`
- **DeepTutor Feishu open-source team coordination** (for team members claiming `Txx` Bitable tasks via `Open-Source Manager`):
  - Local repo: `.github/skills/team-contributor/SKILL.md`
  - Online raw: `https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/team-contributor/SKILL.md`
