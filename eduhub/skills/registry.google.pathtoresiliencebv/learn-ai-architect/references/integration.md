# Integration contract

Primary documentation:
- https://eduhub.deeptutor.info/eduhub-skill-manager.md
- https://github.com/HKUDS/DeepTutor

Recheck `--help` on the installed versions before using version-dependent options.

## Discover and verify

```
eduhub whoami
eduhub search concept
eduhub skill inspect concept-explainer --json --files
eduhub install concept-explainer --version 1.0.0 --workdir <selected-directory> --dir skills
```

DeepTutor uses its own runtime home. Run these inside the configured directory or set `DEEPTUTOR_HOME` to that directory:

```
deeptutor doctor --format json
deeptutor skill install eduhub:concept-explainer@1.0.0
deeptutor skill list
deeptutor kb list
deeptutor memory show
```

Respect DeepTutor's import safety checks. Do not add `--allow-unverified` to work around a refusal. Inspect the actual reason and report it.

For the published architect, install its exact released version with `deeptutor skill install eduhub:learn-ai-architect@1.0.0` and confirm it is visible in Learning Space. Start with a short fictional task and verify a real response uses the selected skill. Skills discovery, model connectivity, retrieval and completed tutoring are different checks.

Keep private files out of public archives. A new knowledge base or source sync can trigger embedding calls; verify the active embedding model and authorization before creating it. A local notebook can hold selected text without promising that vector retrieval has been configured.

## Release workflow

Inspect the public folder and check that only runtime files remain. Choose explicit classification: educators, English instructions (`en`), adult learners, AI education, curriculum and practical AI. Dutch responses are a runtime choice and do not change the package's primary document language.

```
eduhub --no-input skill publish ./learn-ai-architect --version 1.0.0 --track educators --language en --domains ai-education,curriculum --stages adult --forms tool,tutor --tags ai-academy,eduhub,deeptutor,learning --changelog "Initial release" --dry-run
```

Check slug, version, classification, file count and archive size. Publish the identical folder with the same options minus `--dry-run` only within the user's authorized release scope. On failure, report the command and actual error; do not retry speculatively. On success, run inspect, search and installation into a newly created temporary directory, then compare file hashes. Never place login secrets in this folder or in a response.
