---
title: Skills
description: Add reusable SKILL.md playbooks from built-ins, local authoring, ClawHub, or the EduHub community catalog.
quadrant: how-to
---

Skills are **`SKILL.md` playbooks** the model reads on demand. They teach DeepTutor a workflow, style, or domain behavior without adding a new executable service.

## Browse and manage Skills

Open **Personalization → Skills**. Skills are tagged and searchable; built-in office skills (`docx`, `pdf`, `pptx`, `xlsx`) and presets are read-only, while your own skills can evolve with the workflow they describe.

![Skill library](/screenshots/dev/skills.png)

A useful skill says **when** to use it, what inputs it expects, the steps or constraints that matter, and what a successful output looks like. The built-in `skill-creator` helps you author that structure rather than starting from an empty file.

## Skill format

DeepTutor skills follow the open [Agent Skills](https://agentskills.io/specification) specification, the format Claude, Codex and other compatible agents use. Copy a skill folder from another agent into your skill library and it works unchanged; a skill you write in DeepTutor works in those agents too.

```markdown
---
name: my-skill              # a-z, 0-9 and single hyphens; equals the folder name
description: What it does and when to use it.
metadata:                   # optional, string values only
  tags: study, recall       # DeepTutor library tags
  deeptutor-always: "true"  # inject into every turn instead of on demand
---
```

The frontmatter holds only `name`, `description`, `license`, `compatibility`, `allowed-tools` and `metadata`. DeepTutor keeps its own settings under `metadata` (`tags`, `deeptutor-always`, `deeptutor-requires-bins`, `deeptutor-requires-env`, `deeptutor-requires-sandbox`). Skills that still use the older top-level `tags`, `always` or `requires` keys keep working and are converted the next time you save them.

## Import from EduHub

Choose **Import from EduHub** to browse and download community Skills directly into your library. Imports cross a security gate before they become available. See [EduHub](/docs/customize/eduhub/) for discovery, review, safety checks, publishing, and version management.

## Install from the CLI

The CLI installs from EduHub and other catalogs:

```bash
deeptutor skill install <slug>            # EduHub, the default catalog
deeptutor skill install clawhub:<slug>
```

To share a skill on EduHub, open a pull request that adds its folder; see [EduHub](/docs/customize/eduhub/). See the [CLI reference](/docs/developers/reference/cli/) for every `deeptutor skill` command.

## Create, test, and maintain a skill

1. Open **Personalization → Skills** and choose **Account shared skills** or a workspace in **Skill library**. The selected library is the write destination, independent of whichever workspace you were viewing before opening Personalization.
2. Create a skill with a specific name and description, then write the `SKILL.md` procedure. Include the inputs it needs, important constraints, and the shape of the result. Supporting files belong beside the instructions when the workflow needs them.
3. In **Settings → Workspace**, allow the skill for the workspace that should use it. In Home, use the composer's skill selection to narrow the current conversation, then test with a realistic small task.
4. Review the result and revise the instructions. Before deleting a skill, check the workspaces listed in its usage warning; remove or replace their selection so future turns can still follow the workflow.

The runtime resolves same-name skills in this order: workspace-local, account-owned, assigned administrator skill, then built-in. The workspace's allowed skill list still applies. A local override therefore specializes an enabled skill without changing every course that uses the shared version.

## How skills connect to learning

A rubric skill can guide feedback on a document held in Resources, while a revision skill guides a Home conversation about the same course. Guided Learning's study composer uses the workspace's permitted skills too. The skill supplies procedure; it does not contain the learner's progress or replace the course's source materials.

Keep reusable procedures in the account library and course-specific variations in a workspace library. When copying a skill into a Partner's private library, treat it as a snapshot; a Partner bound to that workspace reads the live workspace resources instead.

## See also

- [Personalization](/docs/customize/) — the account shelf and workspace selection
- [EduHub](/docs/customize/eduhub/) — discover and publish community Skills
- [MCP Services](/docs/customize/mcp/) — connect tools that run outside DeepTutor
- [CLI commands](/docs/developers/reference/cli/) — full command reference
