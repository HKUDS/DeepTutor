"use client";

/**
 * 「先想一想」card shown under the tutor's thinking header on a hard question.
 *
 * The tutor model thinks 15–30 s before its first word. For a learner, a
 * small task model writes one prompt about what to look at while she waits
 * (`POST /api/reading/coco/think-card`). The card appears only when the wait
 * is real (no answer after {@link SHOW_AFTER_MS}), shrinks to one line once
 * the answer starts, and asks for no reply.
 */

import { useEffect, useRef, useState } from "react";
import { useIsLearner } from "./LockedPersona";
import { stripCocoPlan } from "@/components/coco/plan/plan";
import { apiFetch, apiUrl } from "@/lib/api";

export const SHOW_AFTER_MS = 4000;

export interface ThinkCardData {
  readonly show: boolean;
  readonly kind: string;
  readonly text: string;
}

interface ChatAttachmentLike {
  readonly type?: string;
  readonly base64?: string;
  readonly mime_type?: string;
}

export interface ChatMessageLike {
  readonly role: string;
  readonly content: string;
  readonly attachments?: readonly ChatAttachmentLike[];
}

export interface ThinkCardRequest {
  readonly text: string;
  readonly previous: string;
  readonly image: string | null;
}

/** What to send: her message, the tutor's reply before it, and her first picture. */
export function cardRequest(
  messages: readonly ChatMessageLike[],
  user: ChatMessageLike,
): ThinkCardRequest {
  const at = messages.lastIndexOf(user);
  // The tutor's hidden plan holds the answer; the card model must not see it.
  const previous = stripCocoPlan(
    at > 0 ? [...messages.slice(0, at)].reverse().find((m) => m.role === "assistant")?.content ?? "" : "",
  );
  const picture = user.attachments?.find(
    (a) => (a.type === "image" || a.mime_type?.startsWith("image/")) && a.base64,
  );
  return {
    text: user.content.slice(0, 4000),
    previous: previous.slice(-4000),
    image: picture ? `data:${picture.mime_type || "image/png"};base64,${picture.base64}` : null,
  };
}

async function fetchCard(request: ThinkCardRequest, signal: AbortSignal): Promise<ThinkCardData | null> {
  const response = await apiFetch(apiUrl("/api/reading/coco/think-card"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
    signal,
  });
  if (!response.ok) return null;
  const data = (await response.json()) as Partial<ThinkCardData>;
  return data.show === true && typeof data.text === "string" && data.text
    ? { show: true, kind: data.kind === "注意" ? "注意" : "想一想", text: data.text }
    : null;
}

/** True once `ms` have passed since `startedAtSeconds` (the turn start). */
function useWaited(startedAtSeconds: number | null | undefined, ms: number): boolean {
  const [waited, setWaited] = useState(false);
  useEffect(() => {
    const start = startedAtSeconds != null ? startedAtSeconds * 1000 : Date.now();
    const timer = window.setTimeout(() => setWaited(true), Math.max(0, start + ms - Date.now()));
    return () => window.clearTimeout(timer);
  }, [startedAtSeconds, ms]);
  return waited;
}

export interface ThinkCardViewProps {
  readonly card: ThinkCardData;
  readonly answering: boolean;
}

export function ThinkCardView({ card, answering }: ThinkCardViewProps) {
  const icon = card.kind === "注意" ? "⚠️" : "🤔";
  if (answering) {
    return (
      <p className="mt-1 text-xs text-[var(--muted-foreground)]" data-testid="coco-think-line">
        {icon} {card.kind}：{card.text}
      </p>
    );
  }
  return (
    <div
      role="note"
      data-testid="coco-think-card"
      className="mt-2 max-w-xl rounded-xl border border-amber-300/70 bg-amber-50 px-4 py-3 text-amber-950 dark:border-amber-500/40 dark:bg-amber-950/30 dark:text-amber-100"
    >
      <p className="text-xs font-semibold opacity-80">
        {icon} 等老师的时候，先{card.kind === "注意" ? "注意" : "想一想"}：
      </p>
      <p className="mt-1 text-[15px] leading-relaxed">{card.text}</p>
    </div>
  );
}

export interface CocoThinkCardProps {
  readonly messages: readonly ChatMessageLike[];
  readonly user: ChatMessageLike;
  /** The tutor's answer so far; non-empty once it starts writing. */
  readonly answer: string;
  readonly startedAt?: number | null;
}

/** Mounted under the streaming assistant message. Learners only. */
export default function CocoThinkCard({ messages, user, answer, startedAt }: CocoThinkCardProps) {
  const learner = useIsLearner();
  const [card, setCard] = useState<ThinkCardData | null>(null);
  const requested = useRef<ChatMessageLike | null>(null);
  const waited = useWaited(startedAt, SHOW_AFTER_MS);
  const answering = answer.trim().length > 0;

  useEffect(() => {
    if (!learner || requested.current === user) return;
    requested.current = user;
    const controller = new AbortController();
    fetchCard(cardRequest(messages, user), controller.signal)
      .then(setCard)
      .catch(() => setCard(null)); // no card is always acceptable
    return () => controller.abort();
    // Request once per user message; later message updates are streaming noise.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [learner, user]);

  // An answer that started before the wait was long enough never shows a card.
  const [shown, setShown] = useState(false);
  useEffect(() => {
    if (card && waited && !answering) setShown(true);
  }, [card, waited, answering]);

  if (!card || !shown) return null;
  return <ThinkCardView card={card} answering={answering} />;
}
