# Evidence-based improvement

Keep two distinct stores: learner attempts and academy operating lessons. Never generalize a person's mistakes into a permanent identity.

1. Observe a real failure, explicit feedback or changed source. Reference a local evidence file and hash it. Record a narrow claim and the context where it applies.
2. Propose one change that addresses the cause. Preserve the previous artifact so the change can be reversed.
3. Test on at least two different cases, including the original failure and a changed scenario. Record baseline and candidate results; compare correctness, teachability, accessibility and source fidelity. Label synthetic tests as synthetic.
4. Adopt only when all recorded cases improve or remain equal, at least one improves, and no critical check fails. The deterministic ledger gate checks recorded scores, not the truth of a review: the agent must inspect the actual evidence.
5. Start later work by retrieving the applicable adopted rules and rechecking their evidence hashes. Changed or missing evidence invalidates automatic reuse. A user correction supersedes an older rule.

Use `python3 scripts/academy_state.py --help` and the [JSON input examples](ledger-examples.md). Submit JSON through a local file rather than putting learner text in a shell command. Keep operational logs in the configured local state directory; never include them in EduHub publishing folders. Do not modify global Codex memory stores as part of this loop.

For a recurring run: inspect the pending queue, feedback and registered source hashes. No change means no new lesson and no notification. A blocker is actionable once; do not repeatedly notify about unchanged unavailable credentials, providers or source paths. Stop at one artifact and record the outcome.
