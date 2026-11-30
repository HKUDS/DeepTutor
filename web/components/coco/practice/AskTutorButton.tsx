"use client";

import { MessageCircleQuestion } from "lucide-react";
import { setPendingPrompt } from "@/lib/pending-prompt";
import { buildTutorPrompt, type TutorPromptInput } from "./prompt";

/**
 * "Ask the AI tutor" from a practice question (CoCo fork).
 *
 * Opens a new chat in a new tab with the question and the learner's work
 * prefilled, so the practice round stays where it was. The chat composer reads
 * the prompt from sessionStorage, which the browser copies into a tab opened
 * with ``window.open`` (no ``noopener``) from the same origin.
 */
export default function AskTutorButton(props: TutorPromptInput) {
  const ask = () => {
    setPendingPrompt(buildTutorPrompt(props));
    window.open("/chat", "_blank");
  };
  return (
    <button
      type="button"
      onClick={ask}
      className="inline-flex items-center gap-1.5 rounded-xl border border-border px-4 py-2.5 text-sm hover:bg-muted"
    >
      <MessageCircleQuestion size={15} />
      {props.revealed ? "看不懂？问 AI 老师" : "不会做？问 AI 老师"}
    </button>
  );
}
