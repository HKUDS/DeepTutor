/**
 * CoCo learning progress: the learner's own summary, and the parent's
 * detailed view of a learner account (admin only). Backend:
 * deeptutor/coco/routes.py.
 */
import { apiFetch, apiUrl } from "@/lib/api";

export type EpisodeStatus = "not_started" | "started" | "watched";

export interface EpisodeProgress {
  material_id: string;
  title: string;
  watched_fraction: number;
  status: EpisodeStatus;
  questions_asked: number;
}

export interface PracticeMistake {
  entry_id: number;
  question: string;
  correct_answer: string;
  last_answer: string;
  last_work: string;
  wrong_times: number;
  mastered_now: boolean;
  last_at: number;
}

export interface PracticeSummary {
  total: number;
  attempted: number;
  mastered: number;
  needs_practice: number;
  /** Parent view only. */
  mistakes?: PracticeMistake[];
}

export interface AskedQuestion {
  text: string;
  at: number;
  episode: string;
}

export interface LessonProgress {
  workspace_id: string;
  title: string;
  videos_total: number;
  videos_watched: number;
  episodes: EpisodeProgress[];
  questions_asked: number;
  practice: PracticeSummary;
  last_activity_at: number | null;
  /** Parent view only. */
  recent_questions?: AskedQuestion[];
}

export interface StudyDay {
  date: string;
  studied: boolean;
}

export interface ProgressReport {
  generated_at: number;
  timezone: string;
  streak_days: number;
  studied_today: boolean;
  last_studied_at: number | null;
  recent_days: StudyDay[];
  lessons: LessonProgress[];
  other_practice: PracticeSummary;
  username?: string;
}

export interface LearnerAccount {
  user_id: string;
  username: string;
}

function timezoneQuery(): string {
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return zone ? `?timezone=${encodeURIComponent(zone)}` : "";
  } catch {
    return "";
  }
}

/** The server's own message (e.g. 「积分不够」) when it sent one. */
export class CocoRequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export async function send<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await apiFetch(apiUrl(path), { cache: "no-store", ...init });
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: unknown };
    const detail = typeof body.detail === "string" ? body.detail : `请求失败（${response.status}）`;
    throw new CocoRequestError(detail, response.status);
  }
  return response.json() as Promise<T>;
}

const getJson = <T,>(path: string): Promise<T> => send<T>(path);

export const withJson = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

/** How far one started material is; materials never opened are absent. */
export interface EpisodeMark {
  material_id: string;
  fraction: number;
  status: EpisodeStatus;
}

export async function fetchEpisodeMarks(): Promise<EpisodeMark[]> {
  const body = await getJson<{ episodes: EpisodeMark[] }>("/api/reading/coco/episodes");
  return body.episodes;
}

export function fetchMyProgress(): Promise<ProgressReport> {
  return getJson(`/api/reading/coco/progress${timezoneQuery()}`);
}

export async function fetchLearners(): Promise<LearnerAccount[]> {
  const body = await getJson<{ learners: LearnerAccount[] }>("/api/coco/admin/learners");
  return body.learners;
}

export function fetchLearnerProgress(userId: string): Promise<ProgressReport> {
  return getJson(
    `/api/coco/admin/learners/${encodeURIComponent(userId)}/progress${timezoneQuery()}`,
  );
}

// -- points -------------------------------------------------------------------

export interface PointsItem {
  kind: "video" | "question" | "streak_day";
  label: string;
  each: number;
  count: number;
  points: number;
}

export interface Reward {
  reward_id: string;
  title: string;
  cost: number;
  active: boolean;
}

export type RedemptionStatus = "pending" | "fulfilled" | "refunded";

export interface Redemption {
  redemption_id: string;
  reward_id: string;
  title: string;
  cost: number;
  status: RedemptionStatus;
  requested_at: number;
  decided_at: number | null;
}

export interface PointsReport {
  earned: { items: PointsItem[]; total: number };
  spent: number;
  balance: number;
  rewards: Reward[];
  redemptions: Redemption[];
}

export function fetchMyPoints(): Promise<PointsReport> {
  return getJson(`/api/reading/coco/points${timezoneQuery()}`);
}

export function redeemReward(rewardId: string): Promise<Redemption> {
  return send(`/api/reading/coco/points/redeem${timezoneQuery()}`, withJson("POST", { reward_id: rewardId }));
}

export function fetchLearnerPoints(userId: string): Promise<PointsReport> {
  return getJson(`/api/coco/admin/learners/${encodeURIComponent(userId)}/points${timezoneQuery()}`);
}

export function decideRedemption(
  userId: string,
  redemptionId: string,
  status: "fulfilled" | "refunded",
): Promise<Redemption> {
  return send(
    `/api/coco/admin/learners/${encodeURIComponent(userId)}/redemptions/${encodeURIComponent(redemptionId)}`,
    withJson("POST", { status }),
  );
}

export function addReward(title: string, cost: number): Promise<Reward> {
  return send("/api/coco/admin/rewards", withJson("POST", { title, cost }));
}

export function updateReward(rewardId: string, title: string, cost: number): Promise<Reward> {
  return send(`/api/coco/admin/rewards/${encodeURIComponent(rewardId)}`, withJson("PUT", { title, cost }));
}

export function removeReward(rewardId: string): Promise<{ ok: boolean }> {
  return send(`/api/coco/admin/rewards/${encodeURIComponent(rewardId)}`, { method: "DELETE" });
}
