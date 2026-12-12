/**
 * Reconcile a saved mastery topic's material rows with the live source library.
 *
 * The create wizard hands the server candidates the learner just clicked. The
 * edit dialog instead starts from rows the server stored, and has to find the
 * matching picks in a library that loads asynchronously, kind by kind. These
 * helpers keep that mapping pure so the wizard, the dialog and their tests
 * cannot disagree about what "the same source" means.
 */

export interface TopicSourceLike {
  kind: string;
  source_id?: string;
  label?: string;
  metadata?: Record<string, unknown> | null;
}

export interface SourceCandidateLike {
  key: string;
  kind: string;
  sourceId: string;
  /** A file source's path inside its knowledge base. */
  path?: string;
  /** The knowledge base a file source lives in. */
  kbName?: string;
  /** The workspace that owns the candidate, when the listing supplies one. */
  content_workspace_id?: string;
}

function workspaceOf(source: TopicSourceLike): string {
  return String(source.metadata?.content_workspace_id ?? "");
}

/**
 * The knowledge-base name inside a stored reference.
 *
 * The same base is written three ways depending on who stored it: a bare name
 * from an older topic, `admin:kb:<name>` from the knowledge manager, and
 * `account:kb:<name>` from the dashboard source library. They are one base,
 * and comparing the raw strings made the edit dialog call still-live
 * materials unavailable.
 */
function knowledgeBaseName(ref: string): string {
  const marker = ":kb:";
  const index = ref.lastIndexOf(marker);
  return index >= 0 ? ref.slice(index + marker.length) : ref;
}

function sameWorkspace(
  source: TopicSourceLike,
  candidate: SourceCandidateLike,
): boolean {
  // A stored row without a workspace is the default workspace, which the
  // listing reports as "".
  return workspaceOf(source) === String(candidate.content_workspace_id ?? "");
}

/** Stable identity for matching a stored row against a hydrated pick. */
export function topicSourceIdentity(source: TopicSourceLike): string {
  const workspace = workspaceOf(source);
  const sourceId = String(source.source_id ?? "");
  if (source.kind === "file") {
    const kbName = knowledgeBaseName(String(source.metadata?.kb_name ?? ""));
    return [workspace, "file", kbName, sourceId].join("|");
  }
  if (source.kind === "knowledge_base") {
    return [workspace, "knowledge_base", knowledgeBaseName(sourceId)].join("|");
  }
  return [workspace, source.kind, sourceId].join("|");
}

export function sourceMatchesCandidate(
  source: TopicSourceLike,
  candidate: SourceCandidateLike,
): boolean {
  if (source.kind !== candidate.kind) return false;
  const sourceId = String(source.source_id ?? "");
  if (source.kind === "file") {
    return (
      candidate.path === sourceId &&
      knowledgeBaseName(candidate.kbName ?? "") ===
        knowledgeBaseName(String(source.metadata?.kb_name ?? "")) &&
      sameWorkspace(source, candidate)
    );
  }
  if (source.kind === "knowledge_base") {
    return (
      knowledgeBaseName(candidate.sourceId) === knowledgeBaseName(sourceId) &&
      sameWorkspace(source, candidate)
    );
  }
  return candidate.sourceId === sourceId;
}

/** Candidate keys for a topic's already-attached materials, goal excluded. */
export function selectedKeysForTopicSources(
  sources: readonly TopicSourceLike[],
  candidates: readonly SourceCandidateLike[],
): Set<string> {
  const keys = new Set<string>();
  for (const source of sources) {
    if (source.kind === "goal") continue;
    const candidate = candidates.find((item) =>
      sourceMatchesCandidate(source, item),
    );
    if (candidate) keys.add(candidate.key);
  }
  return keys;
}

/**
 * Attached materials the live library no longer offers.
 *
 * Saving drops them — a deleted knowledge base must not stay mounted forever —
 * so the dialog names them before the learner commits instead of silently
 * shrinking the list.
 */
export function unmatchedTopicSources(
  sources: readonly TopicSourceLike[],
  candidates: readonly SourceCandidateLike[],
): TopicSourceLike[] {
  return sources.filter(
    (source) =>
      source.kind !== "goal" &&
      !candidates.some((candidate) => sourceMatchesCandidate(source, candidate)),
  );
}
