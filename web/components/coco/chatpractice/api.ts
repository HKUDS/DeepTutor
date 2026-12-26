/**
 * 聊天整理成练习 (parent only). Backend: deeptutor/coco/chat_practice_routes.py.
 */
import { apiUrl } from "@/lib/api";

import { send, withJson } from "../progress/api";

export type QuestionKind = "单选" | "填空" | "简答";

export interface Conversation {
  session_id: string;
  title: string;
  first_at: number;
  last_at: number;
  /** Her messages that day. */
  asked: number;
  photos: number;
  first_question: string;
  organized: { at: number; questions: number } | null;
}

export interface ChatList {
  day: string;
  days: { date: string; count: number }[];
  conversations: Conversation[];
}

export interface DraftQuestion {
  group: number;
  origin: "原题" | "同类题";
  question: string;
  answer: string;
  explanation: string;
  kind: QuestionKind;
  options: string[];
  solved: string;
  /** Numbers of the photos the problem came from (原题 only). */
  photos: number[];
}

/** A photo she sent; `number` matches 「照片N」 in the conversation. */
export interface PhotoRef {
  number: number;
  session_id: string;
  attachment_id: string;
  filename: string;
  found: boolean;
}

export interface Draft {
  questions: DraftQuestion[];
  problems: string[];
  photos: PhotoRef[];
}

export interface ImportQuestion {
  question: string;
  answer: string;
  explanation: string;
  kind: QuestionKind;
  options: string[];
  review: boolean;
  source: string;
  photos: Pick<PhotoRef, "session_id" | "attachment_id" | "filename">[];
}

export interface ImportBody {
  day: string;
  sessions: string[];
  questions: ImportQuestion[];
}

export interface ImportResult {
  created: number;
  duplicates: number;
  review: number;
}

const base = (userId: string) =>
  `/api/coco/admin/learners/${encodeURIComponent(userId)}/chats`;

function timezone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai";
}

/** Parent-only preview URL of one of her photos. */
export function photoUrl(userId: string, photo: PhotoRef): string {
  const parts = [photo.session_id, photo.attachment_id, photo.filename].map(
    encodeURIComponent,
  );
  return apiUrl(`${base(userId)}/${parts[0]}/photos/${parts[1]}/${parts[2]}`);
}

export function fetchChats(userId: string, day?: string): Promise<ChatList> {
  const query = new URLSearchParams({ timezone: timezone() });
  if (day) query.set("day", day);
  return send<ChatList>(`${base(userId)}?${query}`);
}

export function draftChat(userId: string, sessionId: string): Promise<Draft> {
  return send<Draft>(
    `${base(userId)}/${encodeURIComponent(sessionId)}/draft`,
    withJson("POST"),
  );
}

export function importChats(
  userId: string,
  body: ImportBody,
): Promise<ImportResult> {
  return send<ImportResult>(`${base(userId)}/import`, withJson("POST", body));
}
