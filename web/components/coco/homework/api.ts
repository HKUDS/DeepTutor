/**
 * Homework: the parent assigns one lesson's questions, she practises just
 * those. Backend: deeptutor/coco/homework_routes.py.
 */
import { send, withJson } from "../progress/api";

export type HomeworkMode = "new" | "wrong" | "all";

export const MODE_LABELS: Record<HomeworkMode, string> = {
  new: "没做过的",
  wrong: "做错过的",
  all: "全部",
};

export interface Homework {
  homework_id: string;
  tag: string;
  mode: HomeworkMode;
  mode_label: string;
  due: string;
  overdue: boolean;
  created_at: number;
  total: number;
  done: number;
  right: number;
  /** Question ids still to answer, in lesson order. */
  remaining: number[];
  finished_at: number | null;
}

export interface Lesson {
  tag: string;
  total: number;
  unanswered: number;
  wrong: number;
}

export interface ParentHomework {
  homework: Homework[];
  lessons: Lesson[];
  today: string;
}

export interface AssignBody {
  tag: string;
  mode: HomeworkMode;
  /** 0 = every matching question. */
  limit: number;
  due?: string;
}

function timezone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai";
}

const tz = (): string => `timezone=${encodeURIComponent(timezone())}`;
const parentBase = (userId: string): string =>
  `/api/coco/admin/learners/${encodeURIComponent(userId)}/homework`;

// -- learner ----------------------------------------------------------------
export async function fetchMyHomework(): Promise<Homework[]> {
  const body = await send<{ homework: Homework[] }>(
    `/api/reading/coco/homework?${tz()}`,
  );
  return body.homework;
}

export async function fetchMyLessons(): Promise<Lesson[]> {
  const body = await send<{ lessons: Lesson[] }>("/api/reading/coco/lessons");
  return body.lessons;
}

export async function lessonQuestions(
  tag: string,
  mode: HomeworkMode,
  limit: number,
): Promise<number[]> {
  const query = new URLSearchParams({ tag, mode, limit: String(limit) });
  const body = await send<{ ids: number[] }>(
    `/api/reading/coco/lessons/questions?${query}`,
  );
  return body.ids;
}

// -- parent -----------------------------------------------------------------
export function fetchHomework(userId: string): Promise<ParentHomework> {
  return send<ParentHomework>(`${parentBase(userId)}?${tz()}`);
}

export function assignHomework(
  userId: string,
  body: AssignBody,
): Promise<Homework> {
  return send<Homework>(
    `${parentBase(userId)}?${tz()}`,
    withJson("POST", body),
  );
}

export function removeHomework(
  userId: string,
  homeworkId: string,
): Promise<{ ok: boolean }> {
  return send(
    `${parentBase(userId)}/${encodeURIComponent(homeworkId)}`,
    withJson("DELETE"),
  );
}
