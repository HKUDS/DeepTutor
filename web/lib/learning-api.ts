import type { LearningOrigin } from "@/lib/learning-library";
import { apiUrl, apiFetch } from "./api";
import { invalidateClientCache } from "@/lib/client-cache";
import { notifySessionsChanged } from "@/lib/session-events";
import { compareFolders } from "./mastery-folders";
import { scopedUrl } from "./workspace-scope";

export interface ModuleInit {
  id: string;
  name: string;
  order: number;
  pass_threshold?: number;
  knowledge_points: {
    id: string;
    client_ref?: string;
    name: string;
    type: string;
    module_id: string;
    prerequisite_ids?: string[];
    prerequisite_refs?: string[];
    topic_source_ids?: string[];
    topic_source_refs?: string[];
  }[];
}

export interface LearningKnowledgePoint {
  id: string;
  name: string;
  type: string;
  required_visual_tasks?: string[];
}

export interface LearningModule {
  id: string;
  name: string;
  order: number;
  pass_threshold: number;
  knowledge_points: LearningKnowledgePoint[];
}

export interface ProgressDetail {
  book_id: string;
  modules: LearningModule[];
  mastery_levels: Record<string, number>;
  current_module_id?: string;
  current_stage?: string;
  diagnostic?: unknown;
}

export async function fetchProgress(bookId: string): Promise<ProgressDetail> {
  const res = await apiFetch(apiUrl(`/api/mastery-paths/progress/${bookId}`));
  if (!res.ok) throw new Error(`Failed to fetch progress: ${res.status}`);
  return res.json() as Promise<ProgressDetail>;
}

export async function initModules(bookId: string, modules: ModuleInit[]) {
  const res = await apiFetch(
    apiUrl(`/api/mastery-paths/progress/${bookId}/init-modules`),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ modules }),
    },
  );
  if (!res.ok) throw new Error(`Failed to init modules: ${res.status}`);
  return res.json();
}

// ── Mastery map (the dashboard view) ──────────────────────────────────────
// Mirrors deeptutor/learning/policy.py map_summary + next_objective.

export type ObjectiveStatus = "new" | "learning" | "mastered";

export interface MapKnowledgePoint {
  id: string;
  name: string;
  type: string;
  prerequisite_ids: string[];
  topic_source_ids: string[];
  status: ObjectiveStatus;
  mastery: number;
  mastery_source: "system" | "learner" | "";
  override_note: string;
  deferred?: boolean;
}

export interface MapModule {
  id: string;
  name: string;
  /**
   * What this module is for, in one sentence, written when the outline was
   * designed. Empty on outlines built before module objectives existed — every
   * reader falls back to the module name.
   */
  objective: string;
  order: number;
  mastered: number;
  total: number;
  knowledge_points: MapKnowledgePoint[];
}

export interface MasteryMap {
  /** What to call this path — see policy.path_display_name. */
  name: string;
  counts: { mastered: number; learning: number; new: number; total: number };
  due_reviews: number;
  complete: boolean;
  modules: MapModule[];
}

export interface ActiveQuestionGroup {
  question_id: string;
  states: Record<string, "open" | "submitted" | "graded" | "skipped">;
}

export interface NextStep {
  active_group?: ActiveQuestionGroup;
  /** An explicit null means the topic no longer has a pending question. */
  pending_question?: { question_id: string } | null;
  action: string;
  knowledge_point_id: string;
  knowledge_point_name: string;
  knowledge_point_type: string;
  status: string;
  gate: string;
  mastery: number;
  threshold: number;
  reason: string;
  forgetting_risk: number;
  /** The outstanding question's text, when `action` is `answer_pending`. */
  pending_prompt: string;
  /** Session that owns an outstanding question; empty for non-pending steps. */
  session_id: string;
}

export interface MasteryMapResult {
  book_id: string;
  name: string;
  path_revision: number;
  next: NextStep;
  map: MasteryMap;
}

// ── Visual learning board ─────────────────────────────────────────────────

export interface BoardCard {
  id: string;
  name: string;
  type: string;
  module_id: string;
  module_name: string;
  status: ObjectiveStatus;
  mastery_level: number;
  next_review_at: number | null;
  position: { column: number; row: number };
}

export interface BoardModule {
  id: string;
  name: string;
  order: number;
  mastered: number;
  total: number;
  cards: BoardCard[];
}

export interface BoardResult {
  book_id: string;
  name: string;
  path_revision: number;
  cards: BoardCard[];
  modules: BoardModule[];
}

export async function fetchMasteryMap(
  pathId: string,
  init?: RequestInit,
): Promise<MasteryMapResult> {
  const res = await apiFetch(
    apiUrl(`/api/mastery-paths/progress/${encodeURIComponent(pathId)}/map`),
    init,
  );
  if (!res.ok) throw new Error(`Failed to fetch mastery map: ${res.status}`);
  return res.json() as Promise<MasteryMapResult>;
}

export async function fetchLearningBoard(
  pathId: string,
  init?: RequestInit,
): Promise<BoardResult> {
  const res = await apiFetch(
    apiUrl(
      `/api/mastery-paths/progress/${encodeURIComponent(pathId)}/board`,
    ),
    init,
  );
  if (!res.ok) throw new Error(`Failed to fetch learning board: ${res.status}`);
  return res.json() as Promise<BoardResult>;
}

/** Rename a path. An empty name restores the derived display name. */
export async function renameProgress(pathId: string, name: string) {
  const res = await apiFetch(
    apiUrl(`/api/mastery-paths/progress/${encodeURIComponent(pathId)}`),
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    },
  );
  if (!res.ok) throw new Error(`Failed to rename path: ${res.status}`);
  return res.json() as Promise<{ status: string; name: string }>;
}

// ── Activity feed ─────────────────────────────────────────────────────────
// Mirrors deeptutor/learning/models.py MasteryEvent. Every committed change to
// a path emits one, numbered by the path's revision — which is what lets the
// dashboard follow along with a tutoring session running in another tab.

export interface MasteryEvent {
  id: number;
  revision: number;
  event_type: string;
  payload: Record<string, unknown>;
  session_id: string;
  turn_id: string;
  created_at: number;
}

export async function fetchProgressEvents(
  pathId: string,
  afterRevision = 0,
  init?: RequestInit,
): Promise<MasteryEvent[]> {
  const res = await apiFetch(
    apiUrl(
      `/api/mastery-paths/progress/${encodeURIComponent(pathId)}/events?after_revision=${afterRevision}`,
    ),
    init,
  );
  if (!res.ok) throw new Error(`Failed to fetch path events: ${res.status}`);
  return (await res.json()).events as MasteryEvent[];
}

// ── One objective's evidence trail ────────────────────────────────────────
// Mirrors deeptutor/learning/policy.py objective_report.

export interface ObjectiveAttempt {
  result?: LearningEvidence["result"];
  independent?: boolean;
  question_id: string;
  prompt: string;
  answer: string;
  is_correct: boolean;
  error_type: string;
  at: number;
  /** Kept for the audit trail but excluded from every effective count. */
  voided?: boolean;
  void_reason?: string;
}

export interface ObjectiveReview {
  due_at: number | null;
  interval_index: number;
  consecutive_correct: number;
  consecutive_wrong: number;
  stability: number;
  retrievability: number;
  desired_retention: number;
  lapse_count: number;
  forgetting_risk: number;
  reason: string;
  recent_failure?: boolean;
}

export interface LearningEvidence {
  knowledge_point_id: string;
  timestamp: number;
  source: string;
  assessment_type: "quiz" | "qualitative" | "review";
  result: "correct" | "incorrect" | "partial";
  quality: number | null;
  hints_used: number;
  attempt_count: number;
  confidence: number | null;
  response_time: number | null;
  session_id: string;
  turn_id: string;
  visual_context?: { task?: string; sources?: { image_url: string; url: string; source_path: string }[]; hints_used?: number };
}

export interface ObjectiveErrorRecord {
  id: string;
  error_type: string;
  status: string;
  self_attribution: string;
  retries: number;
  created_at: number;
}

export interface ObjectiveReport {
  id: string;
  name: string;
  type: string;
  module_name: string;
  status: ObjectiveStatus;
  gate: "quantitative" | "qualitative";
  mastered: boolean;
  assessed_mastered: boolean;
  explained?: { summary: string; timestamp: number };
  required_visual_tasks?: string[];
  demonstrated_visual_tasks?: string[];
  mastery_source: "system" | "learner" | "";
  override_note: string;
  mastery: number;
  threshold: number;
  attempts: ObjectiveAttempt[];
  correct_count: number;
  /** Attempts still carrying live evidence (voided ones excluded). */
  attempt_count?: number;
  explanation: string;
  review: ObjectiveReview | null;
  // These fields were added after the initial objective report contract.
  // Keep them optional so older API responses and embedded consumers remain
  // readable while the current server includes both values.
  evidence?: LearningEvidence[];
  evidence_count?: number;
  deferred_note?: string;
  /** Identifies the current deferral; send it back unchanged to resume. */
  deferred_at?: number | null;
  errors: ObjectiveErrorRecord[];
  repeated_failure_candidate?: { count: number; question_ids: string[] } | null;
}

export async function fetchObjectiveReport(
  pathId: string,
  objectiveId: string,
  init?: RequestInit,
): Promise<ObjectiveReport> {
  const res = await apiFetch(
    apiUrl(
      `/api/mastery-paths/progress/${encodeURIComponent(pathId)}/objectives/${encodeURIComponent(objectiveId)}`,
    ),
    init,
  );
  if (!res.ok) throw new Error(`Failed to fetch objective: ${res.status}`);
  return (await res.json()).objective as ObjectiveReport;
}

export interface ProgressSummary {
  book_id: string;
  name: string;
  modules_count: number;
  kp_count: number;
  current_stage: string;
  avg_mastery_pct: number;
  updated_at: number;
}

export interface ProgressListResult {
  summaries: ProgressSummary[];
  errors: { book_id: string; error: string }[];
}

export async function fetchAllProgress(): Promise<ProgressListResult> {
  const res = await apiFetch(apiUrl("/api/mastery-paths/progress"));
  if (!res.ok) throw new Error(`Failed to fetch all progress: ${res.status}`);
  return res.json();
}

export async function deleteProgress(bookId: string) {
  const res = await apiFetch(
    apiUrl(`/api/mastery-paths/progress/${encodeURIComponent(bookId)}`),
    { method: "DELETE" },
  );
  if (!res.ok) throw new Error(`Failed to delete progress: ${res.status}`);
  invalidateClientCache("sessions:");
  invalidateClientCache("navigation:learning-index");
  notifySessionsChanged();
  return res.json();
}

export async function redoProgress(bookId: string) {
  const res = await apiFetch(
    apiUrl(`/api/mastery-paths/progress/${encodeURIComponent(bookId)}/redo`),
    { method: "POST" },
  );
  if (!res.ok) throw new Error(`Failed to redo progress: ${res.status}`);
  return res.json();
}

/** Drop an outstanding question, keeping every mastery level already earned. */
export async function skipPendingQuestion(bookId: string) {
  const res = await apiFetch(
    apiUrl(
      `/api/mastery-paths/progress/${encodeURIComponent(bookId)}/skip-question`,
    ),
    { method: "POST" },
  );
  if (!res.ok) throw new Error(`Failed to skip question: ${res.status}`);
  return res.json();
}

export async function importFromBook(
  bookId: string,
  chapters: { title: string; knowledge_points: string[] }[],
) {
  const res = await apiFetch(
    apiUrl(
      `/api/mastery-paths/progress/${encodeURIComponent(bookId)}/import-from-book`,
    ),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chapters }),
    },
  );
  if (!res.ok) throw new Error(`Failed to import from book: ${res.status}`);
  return res.json();
}

export async function generateModulesFromNotebook(
  bookId: string,
  notebookId: string,
  records: { id: string; type: string; title: string; output: string }[],
): Promise<{ modules: ModuleInit[] }> {
  const res = await apiFetch(
    apiUrl(
      `/api/mastery-paths/progress/${encodeURIComponent(bookId)}/generate-from-notebook`,
    ),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ notebook_id: notebookId, records }),
    },
  );
  if (!res.ok)
    throw new Error(`Failed to generate modules from notebook: ${res.status}`);
  return res.json();
}

// ── Mastery Path V2 product surface ──────────────────────────────────────

// Mirrors deeptutor/learning/models.py TopicSourceKind.
export type TopicSourceKind =
  | "goal"
  | "book"
  | "notebook"
  | "knowledge_base"
  | "file"
  | "chat"
  | "question_bank"
  | "cowriter"
  | "partner_group";

export interface TopicSource {
  id: string;
  kind: TopicSourceKind;
  source_id: string;
  label: string;
  excerpt: string;
  position: number;
  available: boolean;
  metadata: Record<string, unknown>;
  created_at: number;
}

export interface TopicSourceInput {
  id?: string;
  client_ref?: string;
  kind: TopicSourceKind;
  source_id?: string;
  label: string;
  excerpt?: string;
  available?: boolean;
  metadata?: Record<string, unknown>;
}

export interface TopicMetadata {
  path_id: string;
  goal: string;
  description: string;
  emoji: string;
  map_seed: number;
  status: "active" | "archived";
  created_at: number;
  updated_at: number;
  pinned?: boolean;
  /** The folder the path is filed in; "" (or absent) means Uncategorized. */
  folder_id?: string;
}

/** A single-level folder that groups Mastery Paths in lists. */
export interface MasteryFolder {
  folder_id: string;
  name: string;
  created_at: number;
  updated_at: number;
  /** Active paths filed in it. */
  path_count: number;
}

export interface TopicReview {
  id: string;
  knowledge_point_id: string;
  knowledge_point_name: string;
  knowledge_type: string;
  due_at: number;
  priority: number;
  due: boolean;
  forgetting_risk: number;
  reason: string;
  stability: number;
  retrievability: number;
  desired_retention: number;
  lapse_count: number;
  recent_failure: boolean;
  repeated_independent_failures?: number;
  recommended_rank?: number | null;
  evidence_source?: string;
  evidence_id?: string;
}

export interface MasteryReviewSettings {
  paused: boolean;
  desired_retention: number;
  scope: "path";
  strategy?: ReviewStrategy | null;
}

export type ReviewIntervalType = "memory" | "concept" | "procedure" | "design";

export interface ReviewStrategy {
  template_id: string;
  name: string;
  description: string;
  builtin: boolean;
  desired_retention: number | null;
  intervals: Record<ReviewIntervalType, number[]>;
  created_at: number;
  updated_at: number;
}

export interface ReviewStrategyInput {
  name: string;
  description?: string;
  desired_retention?: number | null;
  intervals: Record<ReviewIntervalType, number[]>;
}

export interface MasteryTopic extends LearningOrigin {
  path_id: string;
  name: string;
  metadata: TopicMetadata;
  /** Memberships travel with the topic for the learning sidebar. */
  folders?: Pick<MasteryFolder, "folder_id" | "name">[];
  /** First membership for single-folder clients. */
  folder_name?: string;
  sources: TopicSource[];
  path_revision: number;
  study_selections?: Record<string, string>;
  prerequisite_check?: PrerequisiteCheck | null;
  next: NextStep;
  map: MasteryMap;
  reviews: TopicReview[];
  module_checks?: ModuleCheckSummary[];
  review_settings?: MasteryReviewSettings;
  /** Null until the tutor has asked the learner about themselves. */
  learner_profile: LearnerProfile | null;
  session_count: number;
  updated_at: number;
}

export interface PrerequisiteCheckResult {
  result: "correct" | "incorrect" | "partial";
  independent: boolean | null;
  assessment_scope?: string;
}

export interface PrerequisiteCandidate {
  knowledge_point_id: string;
  name: string;
  reason: "recent_failure" | "review_due" | "visual_evidence_needed" | "learner_declared" | "unassessed" | "previously_assessed" | "gate_not_met";
  latest_result: PrerequisiteCheckResult | null;
  assessed_mastered: boolean;
}

export interface PrerequisiteCheck {
  check_id: string;
  status: "checking" | "returning" | "stale";
  origin_id: string;
  origin_name: string;
  prerequisite_id: string;
  prerequisite_name: string;
  focus_id: string;
  origin_session_id: string;
  check_session_id: string;
  return_session_id: string;
  latest_result?: PrerequisiteCheckResult | null;
  assessed_mastered?: boolean;
}

export type ModuleCheckStatus = "in_progress" | "paused" | "finished" | "cancelled" | "stale";
export type ModuleCheckAction = "resume" | "pause" | "finish" | "cancel";

export interface ModuleCheckCriterion {
  criterion_id: string;
  knowledge_point_id: string;
  name: string;
  kind: "quiz" | "qualitative" | "visual";
  visual_task: string;
  result: "unchecked" | "invalidated" | "unverified" | "partial_coverage" | "independent_correct" | "assisted_correct" | "qualitative_correct" | "partial" | "incorrect";
  feedback?: string;
  receipt_id?: string;
  question_ids: string[];
  evidence_ids: string[];
}

export interface ModuleCheckSummary {
  run_id: string;
  module_id: string;
  module_name: string;
  session_id: string;
  status: ModuleCheckStatus;
  full_scope: boolean;
  path_revision: number;
  created_at: number;
  total: number;
  checked: number;
  independent_correct: number;
  qualitative_correct: number;
  has_pending_question: boolean;
}

export interface ModuleCheck extends ModuleCheckSummary {
  criteria: ModuleCheckCriterion[];
}

/** One selected document the generated outline did not account for. */
export interface TopicCoverageGap {
  /** The source it came from — a knowledge base name, or a file's own label. */
  label: string;
  document: string;
}

/**
 * How much of the learner's selected material the outline accounts for.
 *
 * `reported: false` means the model named no materials at all, so nothing can
 * be concluded — showing every document as missed would send the learner
 * regenerating an outline that may already cover them.
 */
export interface TopicCoverage {
  documents: number;
  covered: number;
  missing: TopicCoverageGap[];
  reported: boolean;
}

export interface TopicDraft {
  description: string;
  modules: ModuleInit[];
  /** Server-hydrated source states (for example KB retrieval availability). */
  sources?: TopicSourceInput[];
  /** Regions this material justifies — scales with the documents selected. */
  module_limit?: number;
  coverage?: TopicCoverage;
}

export interface GenerateTopicInput {
  name: string;
  goal: string;
  sources: TopicSourceInput[];
  /** Documents a previous draft missed, to be covered by this one. */
  must_cover?: string[];
}

export interface CreateTopicInput extends Omit<GenerateTopicInput, "name"> {
  /**
   * Optional: a goal the learner did not name is named after its own goal
   * text, server-side, and stays renameable afterwards.
   */
  name?: string;
  description?: string;
  emoji?: string;
  /** Empty when the outline is to be designed in the goal's first session. */
  modules: ModuleInit[];
  /** Empty selection means Uncategorized. */
  folder_ids?: string[];
}

/** Mirrors deeptutor/learning/models.py LearnerProfile. */
export interface LearnerProfile {
  prior_knowledge: string;
  target_level: string;
  time_budget: string;
  preferences: string;
  teaching_strategy?: "probe_first" | "teach_first";
  notes: string;
  updated_at: number;
}

export interface TopicSession {
  session_id: string;
  title: string;
  created_at: number;
  updated_at: number;
  status: string;
  active_turn_id: string;
  message_count: number;
  last_message: string;
  pinned: boolean;
  archived: boolean;
  is_module_check?: boolean;
  has_pending_question: boolean;
}

/** A failed mastery request; the status lets callers tell a conflict apart. */
export class MasteryRequestError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "MasteryRequestError";
    this.status = status;
  }
}

export function selectStudyPoint(
  pathId: string,
  sessionId: string,
  pointId: string,
  revision: number,
): Promise<MasteryTopic> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/study-point`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId,
        knowledge_point_id: pointId,
        expected_revision: revision,
      }),
    },
    "select a knowledge point",
  );
}

export async function masteryJson<T>(
  path: string,
  init?: RequestInit,
  action = "load mastery data",
): Promise<T> {
  const res = await apiFetch(apiUrl(path), init);
  if (!res.ok) {
    let detail = "";
    try {
      const payload = (await res.json()) as { detail?: string };
      detail = payload.detail ? `: ${payload.detail}` : "";
    } catch {
      // The status remains actionable when an upstream proxy returns HTML.
    }
    throw new MasteryRequestError(
      `Failed to ${action} (${res.status})${detail}`,
      res.status,
    );
  }
  return res.json() as Promise<T>;
}

export async function fetchMasteryTopics(
  init?: RequestInit,
): Promise<MasteryTopic[]> {
  const result = await masteryJson<{ topics: MasteryTopic[] }>(
    "/api/mastery-paths/topics",
    init,
    "load topics",
  );
  if (!Array.isArray(result.topics)) {
    throw new Error(
      "Failed to load topics: the server returned an invalid response",
    );
  }
  return result.topics;
}

/** Just enough to name a topic. See ``fetchMasteryTopicIndex``. */
export interface MasteryTopicLabel {
  path_id: string;
  name: string;
  emoji: string;
}

/**
 * The id → name map, without each topic's knowledge map and source excerpts.
 *
 * The sidebar groups study conversations under their topic and reloads on
 * every stream end, so it wants the labels and nothing else; `fetchMasteryTopics`
 * would ship kilobytes per topic to render a header.
 */
export async function fetchMasteryTopicIndex(
  init?: RequestInit,
): Promise<MasteryTopicLabel[]> {
  const result = await masteryJson<{ topics: MasteryTopicLabel[] }>(
    "/api/mastery-paths/topics/index",
    init,
    "load topic index",
  );
  return Array.isArray(result.topics) ? result.topics : [];
}

/** One question the learner could ask here and the objective it refers to. */
export async function fetchMasteryAskHint(
  pathId: string,
  sessionId: string,
  init?: RequestInit,
) {
  const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
  const result = await masteryJson<{ hint?: string; knowledge_point_id?: string }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/ask-hint${query}`,
    init,
    "load ask hint",
  );
  return {
    hint: typeof result.hint === "string" ? result.hint : "",
    pointId: typeof result.knowledge_point_id === "string" ? result.knowledge_point_id : "",
  };
}

export function fetchMasteryTopic(
  pathId: string,
  init?: RequestInit,
): Promise<MasteryTopic> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}`,
    init,
    "load topic",
  );
}

export function setMasteryTopicArchived(
  pathId: string,
  archived: boolean,
): Promise<MasteryTopic> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/archive`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ archived }),
    },
    "update topic archive status",
  );
}

export function updateMasteryReviewSettings(
  pathId: string,
  settings: { desired_retention: number } | { paused: boolean },
): Promise<MasteryTopic> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/review-settings`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settings),
    },
    "update review settings",
  );
}

export function fetchMasteryReviewStrategies(
  init?: RequestInit,
): Promise<{ strategies: ReviewStrategy[] }> {
  return masteryJson(
    "/api/mastery-paths/review-strategies",
    init,
    "load review strategies",
  );
}

export function createMasteryReviewStrategy(
  input: ReviewStrategyInput,
): Promise<ReviewStrategy> {
  return masteryJson("/api/mastery-paths/review-strategies", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  }, "create review strategy");
}

export function updateMasteryReviewStrategy(
  templateId: string,
  input: ReviewStrategyInput,
): Promise<ReviewStrategy> {
  return masteryJson(
    `/api/mastery-paths/review-strategies/${encodeURIComponent(templateId)}`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    },
    "update review strategy",
  );
}

export function duplicateMasteryReviewStrategy(
  templateId: string,
  name: string,
): Promise<ReviewStrategy> {
  return masteryJson(
    `/api/mastery-paths/review-strategies/${encodeURIComponent(templateId)}/duplicate`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    },
    "duplicate review strategy",
  );
}

export function deleteMasteryReviewStrategy(
  templateId: string,
): Promise<{ deleted: boolean }> {
  return masteryJson(
    `/api/mastery-paths/review-strategies/${encodeURIComponent(templateId)}`,
    { method: "DELETE" },
    "delete review strategy",
  );
}

export function bindMasteryReviewStrategy(
  pathId: string,
  templateId: string,
): Promise<MasteryTopic> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/review-strategy`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ template_id: templateId }),
    },
    "update review strategy",
  );
}

/** Change what a conversation is doing, from the learner's own mode buttons. */
export async function setMasterySessionMode(
  pathId: string,
  sessionId: string,
  mode: string,
): Promise<{ session_id: string; mode: string }> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/sessions/${encodeURIComponent(
      sessionId,
    )}/mode`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode }),
    },
  );
}

export function generateMasteryTopicDraft(
  input: GenerateTopicInput,
): Promise<TopicDraft> {
  return masteryJson(
    "/api/mastery-paths/topics/draft",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    },
    "generate learning route",
  );
}

export function createMasteryTopic(
  input: CreateTopicInput,
): Promise<MasteryTopic> {
  return masteryJson(
    "/api/mastery-paths/topics",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    },
    "create topic",
  );
}

export function updateMasteryTopicMap(
  pathId: string,
  modules: ModuleInit[],
  expectedRevision: number,
): Promise<MasteryTopic> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/map`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ modules, expected_revision: expectedRevision }),
    },
    "update route",
  );
}

/**
 * Replace the materials an existing goal teaches from.
 *
 * The goal row is server-owned and is not sent; everything else is the
 * learner's list. The outline and mastery evidence are untouched.
 */
export function updateMasteryTopicSources(
  pathId: string,
  sources: TopicSourceInput[],
  expectedRevision?: number,
): Promise<MasteryTopic> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/sources`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sources, expected_revision: expectedRevision }),
    },
    "update materials",
  );
}

export async function fetchMasteryTopicSessions(
  pathId: string,
  init?: RequestInit,
): Promise<TopicSession[]> {
  const result = await masteryJson<{
    path_id: string;
    sessions: TopicSession[];
  }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/sessions`,
    init,
    "load topic sessions",
  );
  if (!Array.isArray(result.sessions)) {
    throw new Error(
      "Failed to load topic sessions: the server returned an invalid response",
    );
  }
  return result.sessions;
}

export function setMasteryTopicPinned(
  pathId: string,
  pinned: boolean,
  workspaceId?: string,
): Promise<{ pinned: boolean }> {
  return masteryJson(
    scopedUrl(`/api/mastery-paths/topics/${encodeURIComponent(pathId)}/pin`, workspaceId),
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pinned }),
    },
    "update topic pin",
  );
}

export async function fetchMasteryFolders(
  init?: RequestInit,
): Promise<MasteryFolder[]> {
  const result = await masteryJson<{ folders: MasteryFolder[] }>(
    "/api/mastery-paths/folders",
    init,
    "load folders",
  );
  // The server orders by SQLite NOCASE; menus and the atlas must agree on one
  // order, so folders are sorted the way the atlas groups them.
  return Array.isArray(result.folders)
    ? [...result.folders].sort((a, b) =>
        compareFolders(
          { id: a.folder_id, name: a.name },
          { id: b.folder_id, name: b.name },
        ),
      )
    : [];
}

export function createMasteryFolder(name: string): Promise<MasteryFolder> {
  return masteryJson(
    "/api/mastery-paths/folders",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    },
    "create folder",
  );
}

export function renameMasteryFolder(
  folderId: string,
  name: string,
): Promise<MasteryFolder> {
  return masteryJson(
    `/api/mastery-paths/folders/${encodeURIComponent(folderId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    },
    "rename folder",
  );
}

/** Delete a folder; the paths in it move to Uncategorized. */
export function deleteMasteryFolder(
  folderId: string,
): Promise<{ deleted: boolean }> {
  return masteryJson(
    `/api/mastery-paths/folders/${encodeURIComponent(folderId)}`,
    { method: "DELETE" },
    "delete folder",
  );
}

/** Replace only the topic's folder memberships. */
export function setMasteryTopicFolders(
  pathId: string,
  folderIds: string[],
): Promise<MasteryTopic> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/folder`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder_ids: folderIds }),
    },
    "move topic",
  );
}
