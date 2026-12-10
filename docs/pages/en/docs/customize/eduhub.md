---
title: EduHub
description: Discover community Skills, inspect them before installation, import them through DeepTutor's safety gate, and publish your own versions.
quadrant: how-to
---

[EduHub](/eduhub/) is the community skills catalog. Browse it on the website or import a skill and its supporting files directly into your DeepTutor library.

## Discover from the Web UI

Open **Personalization → Skills → Import from EduHub**. The in-app catalog lets you search community Skills, inspect their description and version, open the corresponding EduHub page, and install into the library selected in Skills: account shared skills or a specific workspace. Check that scope before importing.

![Open the Skills library to import community playbooks](/screenshots/dev/skills.png)

The catalog is intentionally an import flow rather than a second runtime. Once installed, an EduHub Skill behaves like any other local Skill and is read on demand by the model.

## The installation safety gate

Before an imported package becomes available, DeepTutor:

1. checks the Hub's verdict and package metadata;
2. extracts into a controlled destination with path traversal protection;
3. rejects binaries and unsafe archive content;
4. scans for prompt self-injection patterns;
5. records the installed source and version for later updates.

This does not make every community instruction trustworthy. Read the Skill before enabling it in a sensitive workflow, just as you would review a script or dependency.

## Submit a skill to the catalog

Every EduHub skill is a standard [Agent Skills](https://agentskills.io/specification) folder, the format Claude, Codex and other compatible agents also load. Add the folder — `SKILL.md` plus any support files — with an `eduhub.json` catalog card at `eduhub/skills/<your-github-username>/<skill-name>/`, and open a pull request to `dev`. A skill written for another agent can be submitted unchanged as long as its frontmatter follows the specification, and every download unpacks into a `<skill-name>/` folder other agents can use as-is. Bump the version when you update a published skill. The [submission guide](https://github.com/HKUDS/DeepTutor/tree/dev/eduhub#how-to-submit-a-skill) covers the file format, author identity, and collaborators. See [Contribute](/contribute/) for other ways to help.

The card files the skill under one of four EduHub tracks — `academics` (Academics), `skills-interests` (Skills & Interests), `educators` (For Educators) or `companions` (Companions) — with finer topics in its `tags`. The track lives only in `eduhub.json`, so `SKILL.md` stays a plain Agent Skills file.

## EduHub and other catalogs

EduHub is the community experience integrated into the Web UI. DeepTutor can also install from other supported Skill catalogs, such as ClawHub, through an explicit catalog prefix:

```bash
deeptutor skill install clawhub:<slug>
```

## See also

- [Skills](/docs/customize/skills/) — how Skills work after they enter DeepTutor
- [CLI commands](/docs/developers/reference/cli/) — full Skill command reference
- [DeepTutor Ecosystem](/docs/customize/) — compare Skills with MCP Services and CLI Apps
