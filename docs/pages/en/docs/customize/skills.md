---
title: Skills, HTML Pages & EduHub
description: Author open Agent Skills (SKILL.md) and offline Interactive HTML Pages via Chat Create mode, import from EduHub through DeepTutor's safety gate, or contribute in one click.
quadrant: how-to
---

Skills are **`SKILL.md` playbooks** the model reads on demand to learn a reusable workflow, rubric, or teaching procedure—without installing executable code. DeepTutor follows the open [Agent Skills](https://agentskills.io/specification) format shared with Claude Code, Codex, and other compatible agents, pairs it with account-owned **Interactive HTML Pages** (`/space/html`), and integrates directly with the [EduHub](/eduhub/) community catalog.

## 1. Browse, author, and scope Skills

Open **Account Menu → Apps and extensions → Skills** (`/space/skills`) to search built-in read-only skills (`docx`, `pdf`, `pptx`, `xlsx`, `skill-creator`) alongside your own editable skills.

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

### Create a skill or HTML page in chat

In the chat composer tray next to **Mode**, select **Create**, then choose **Skill** or **HTML**, and describe what you want. Create mode is additive—your normal chat tools, knowledge bases, and attachments stay active while you iterate.

DeepTutor responds with an inline **draft card** (`CreationDraftCard`) containing editable fields, a references inspector, and—for HTML drafts—a live sandboxed preview so you can interact with the lesson right inside the thread. Nothing is written to disk until you press **Approve and save**. To refine a draft, describe what should change and review the updated card.

Saved skills appear in **Account Menu → Apps and extensions → Skills** (`/space/skills`), and saved interactive lessons appear in **Account Menu → Personalization → HTML pages** (`/space/html`), where you can open, download, share, or delete them.

#### Offline sandboxed HTML validation

Interactive HTML pages belong to your account and always render inside an isolated sandbox without network access or access to your DeepTutor data. Before a draft can be approved, DeepTutor's validator (`check_page()`) verifies that the document is completely self-contained:

- Starts with `<!doctype html>`, includes an `<html>` root, and defines a non-empty `<title>` (shown as the page's display name).
- Excludes tags that cannot run safely offline (`<base>`, `<iframe>`, `<object>`, `<embed>`, `<form>`, and `<meta http-equiv="refresh">`).
- Inlines all scripts, styles, and assets—external `src`/`href`/`srcset` URLs and CSS `@import` or `url(...)` references to external files are rejected (only in-page `#` anchors and `data:` URIs are permitted).

### Drag a skill into chat to install it

Drop a skill folder, a ZIP archive, or a single `SKILL.md` on the composer and say "install this", or just send it. DeepTutor reads the content first, tells you what the skill does and what to watch for, then shows an install card with the number of files, whether it includes scripts, and which files are left out.

- Nothing is written to your account library until you press **Install**. The original files are copied as they are; the model never rewrites them.
- When an archive holds several skills, say which ones you want. Each gets its own card.
- If you already have a skill with the same name, the button reads **Replace**, and nothing is overwritten until you press it.
- If the current workspace only allows chosen skills, the new one is added to its list. You can use it from your next message on.
- Scripts that come with a skill can be read but not run directly. Images, PDFs, and other binary files are left out.

You can also drop a skill in just to ask whether it looks safe, without installing it. Partner conversations do not support this; choose a partner's skills in its settings. Restricted learning accounts cannot install skills either.

<a id="eduhub"></a>

## 2. Import community Skills & lessons from EduHub

Open **Account Menu → Apps and extensions → Skills → Import from EduHub** (or browse [EduHub](/eduhub/) online) to search community playbooks, inspect versions, and install into your chosen library. You can also install from the terminal across catalogs:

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

### Use EduHub in chat

Tell DeepTutor what you want to learn. It can search EduHub and show matching resources as cards below its answer. Open a lesson card and the interactive HTML runs right in the conversation. Skill cards have an **Install** button, and nothing is added to your library until you press it. Lessons run in an isolated sandbox without network access or access to your DeepTutor data. When a search finds a resource, DeepTutor sends its id to EduHub so the resource’s public search count goes up. Your question is not sent.

## 3. Contribute a Skill or Interactive HTML Lesson to EduHub

### Share a skill from DeepTutor

1. Open a skill you wrote (`/space/skills`) and click **Share to EduHub**. Your model reads the skill and writes the name, the English introduction, the category and the tags. You can change all of them.
2. Look through the lists of files. The first one becomes public. The second one stays out, because EduHub only takes common text files.
3. Click **Connect GitHub** and approve it on GitHub. You do this once; feedback uses the same connection. The skill is published under your GitHub name.
4. Choose a license, confirm that you may share the files and click **Share**.

DeepTutor files an issue under your name in the main repository. A workflow checks it, opens the pull request and replies with the link. After a maintainer merges it, the skill appears on EduHub with the next site update.

- **Update a skill**: edit it in DeepTutor and share it again. The version goes up by itself, and only the account that published the skill can update it.
- **What cannot be shared from here**: built-in and assigned skills, skills imported from someone else, and skills larger than about 45 KB after compression. DeepTutor also stops when it finds something that looks like a key.
- **Waiting for review**: you can have three skills waiting at a time.

For a larger skill, or if you prefer to prepare it with your own AI coding agent, click **Use my AI coding agent instead** in the same window.

### Contribute an HTML page

Open a saved page (`/space/html`) and click **Contribute to EduHub**. Download the page and copy the prompt for your AI coding agent, which prepares the pull request with you. See also the [Contribute page](https://deeptutor.info/contribute/).

### Where entries live

Every EduHub entry lives transparently in the main repository:

- **Skills** at `eduhub/skills/<your-github-username>/<skill-name>/` — your standard `SKILL.md` folder plus an `eduhub.json` catalog card (`category` set to `academics`, `skills-interests`, `educators`, or `companions`, plus `tags` and `version`).
- **Interactive HTML Lessons** at `eduhub/interactives/<your-github-username>/<lesson-name>/` — your self-contained `index.html` plus its `eduhub.json` catalog card.

To open the pull request yourself, target `dev`. Automated checks verify your GitHub ownership and offline HTML safety. See the [EduHub submission guide](https://github.com/HKUDS/DeepTutor/tree/dev/eduhub#how-to-submit-a-skill) and [CLI command reference](/docs/developers/reference/cli/).
