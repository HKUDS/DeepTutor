---
title: Skills & EduHub
description: Author open Agent Skills (SKILL.md), import community playbooks from EduHub through DeepTutor's safety gate, or publish your own via Pull Request.
quadrant: how-to
---

Skills are **`SKILL.md` playbooks** the model reads on demand to learn a reusable workflow, rubric, or teaching procedure—without installing executable code. DeepTutor follows the open [Agent Skills](https://agentskills.io/specification) format shared with Claude Code, Codex, and other compatible agents, and integrates directly with the [EduHub](/eduhub/) community catalog.

## 1. Browse, author, and scope Skills

Open **Personalization → Skills** to search built-in read-only skills (`docx`, `pdf`, `pptx`, `xlsx`, `skill-creator`) alongside your own editable skills.

![Skill library](/screenshots/dev/skills.png)

```markdown
---
name: my-skill              # a-z, 0-9, single hyphens; matches folder name
description: What it does and when to use it.
metadata:                   # optional, string values only
  tags: study, recall       # DeepTutor library tags
  deeptutor-always: "true"  # inject on every turn instead of on demand
---
```

1. Select the write destination under **Skill library** (**Account shared skills** for cross-workspace procedures, or a specific workspace for course-specific overrides).
2. Create a skill (or ask `skill-creator` to scaffold it) defining **when** to trigger, required inputs, key constraints, and expected output shape.
3. Enable the skill for target workspaces in **Settings → Workspace**, then test it on a real task in **Chat**.

Same-name skills resolve in priority order: **workspace-local → account-owned → admin-assigned → built-in** (subject to the workspace's allowed list).

<a id="eduhub"></a>

## 2. Import community Skills from EduHub & CLI

Open **Personalization → Skills → Import from EduHub** (or browse [EduHub](/eduhub/) online) to search community playbooks, inspect versions, and install into your chosen library. You can also install from the terminal across catalogs:

```bash
deeptutor skill install <slug>            # EduHub (default catalog)
deeptutor skill install clawhub:<slug>    # ClawHub catalog prefix
```

### Five-step installation safety gate

Before any imported package becomes active, DeepTutor:

1. Verifies Hub metadata and review status;
2. Extracts into a controlled directory with path-traversal protection;
3. Rejects executables, binaries, and unsafe archive entries;
4. Scans for prompt self-injection patterns;
5. Records source and version metadata for future updates.

Always read imported instructions before enabling them in sensitive workflows.

## 3. Publish a Skill to EduHub via Pull Request

Every EduHub entry lives transparently in the main repository at `eduhub/skills/<your-github-username>/<skill-name>/` containing your standard `SKILL.md` folder plus an `eduhub.json` catalog card (`category` set to `academics`, `skills-interests`, `educators`, or `companions`, plus `tags` and `version`). Open a Pull Request against `dev`—automated ownership checks verify your GitHub identity. See the [EduHub submission guide](https://github.com/HKUDS/DeepTutor/tree/dev/eduhub#how-to-submit-a-skill) and [CLI command reference](/docs/developers/reference/cli/).
