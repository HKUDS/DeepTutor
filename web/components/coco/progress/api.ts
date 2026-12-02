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

async function getJson<T>(path: string): Promise<T> {
  const response = await apiFetch(apiUrl(path));
  if (!response.ok) throw new Error(`Request failed (${response.status})`);
  return response.json() as Promise<T>;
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
