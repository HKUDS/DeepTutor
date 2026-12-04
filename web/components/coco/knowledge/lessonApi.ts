import { apiFetch, apiUrl } from "@/lib/api";

export type LessonStep =
  "notes" | "teacher" | "kb" | "videos" | "grant" | "practice";

/** Folders and names one lesson is imported with (see lesson_options.py). */
export interface LessonOptions {
  grade: string;
  source_dir: string;
  voice: string;
  voice_root: string;
  video_dir: string;
  tsx_dir: string;
  skip_missing_voice: boolean;
  teacher_dir: string;
  textbook_dir: string;
  card_patterns: string;
  folder: string;
  learner: string;
  practice_dir: string;
  /** 整理稿 names for practice, ";"-separated; "" = automatic. */
  practice_from: string;
}

/** "skip": the step does not apply (a lesson without videos). */
export type StepState = "done" | "failed" | "stale" | "pending" | "skip";

export interface StepStatus {
  state: StepState;
  /** When the page last ran this step ("12-03 14:05"), if it did. */
  at: string | null;
}

export interface LessonRow {
  key: string;
  grade: string;
  name: string;
  options: LessonOptions;
  defaults: LessonOptions;
  has_teacher_png: boolean;
  has_card_png: boolean;
  has_textbook: boolean;
  /** False for a lesson made only from 教师版/教材: no notes, videos or grant. */
  has_video: boolean;
  /** 整理稿 step 2 makes: 教师版, 教材版, 练习册, 知识卡 … */
  material_labels: string[];
  /** Where practice questions come from now (the automatic choice when unset). */
  practice_sources: string[];
  sheets: number;
  extras: boolean;
  notes: number;
  materials: number;
  videos_ready: number;
  in_kb: number;
  steps: Record<LessonStep, StepStatus>;
}

export interface LessonJob {
  job_id: string;
  lesson: string;
  step: LessonStep;
  state: "running" | "done" | "failed";
  lines: string[];
  next: number;
}

export interface LessonList {
  lessons: LessonRow[];
  error: string | null;
  voices: string[];
  learners: string[];
  douyin_root: string;
  extra_path: string;
  running: LessonJob | null;
}

export interface FolderListing {
  path: string;
  parent: string | null;
  dirs: string[];
  /** png/jpg/pdf files, when asked for. */
  files?: string[];
}

async function send<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await apiFetch(apiUrl(path), { cache: "no-store", ...init });
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as {
      detail?: unknown;
    };
    throw new Error(
      typeof body.detail === "string"
        ? body.detail
        : `请求失败（${response.status}）`,
    );
  }
  return response.json() as Promise<T>;
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export function fetchLessons(kb: string): Promise<LessonList> {
  return send(`/api/coco/admin/lessons?kb=${encodeURIComponent(kb)}`);
}

export function saveRootSettings(douyinRoot: string, extraPath: string) {
  return send<{ douyin_root: string; extra_path: string }>(
    "/api/coco/admin/lessons/settings",
    json("PUT", { douyin_root: douyinRoot, extra_path: extraPath }),
  );
}

export function saveLessonOptions(
  lesson: string,
  options: LessonOptions,
): Promise<LessonOptions> {
  return send(
    "/api/coco/admin/lessons/options",
    json("PUT", { lesson, options }),
  );
}

export function browseFolder(
  path: string,
  files = false,
): Promise<FolderListing> {
  const query = `path=${encodeURIComponent(path)}${files ? "&files=true" : ""}`;
  return send(`/api/coco/admin/lessons/browse?${query}`);
}

export function runLessonStep(body: {
  kb: string;
  lesson: string;
  step: LessonStep;
  options: LessonOptions;
  force?: boolean;
}): Promise<LessonJob> {
  return send("/api/coco/admin/lessons/run", json("POST", body));
}

export function fetchLessonJob(
  jobId: string,
  since: number,
): Promise<LessonJob> {
  return send(
    `/api/coco/admin/lessons/jobs/${encodeURIComponent(jobId)}?since=${since}`,
  );
}
