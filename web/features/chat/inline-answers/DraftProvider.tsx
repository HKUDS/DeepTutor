"use client";

import {
  createContext, useContext, useEffect, useState,
  type Dispatch, type ReactNode, type SetStateAction,
} from "react";
import { RECOVERY_PRINCIPAL_CHANGED } from "@/lib/recovery-principal";
import type { AnswerAttachmentPayload } from "./answer-attachment";

export type Draft = AnswerAttachmentPayload & { mode: "editing" | "manual" | "excluded" };
type Sessions = ReadonlyMap<string, ReadonlyMap<string, Draft>>;
const DraftContext = createContext<[Sessions, Dispatch<SetStateAction<Sessions>>] | null>(null);

/** Keep private card text in memory, within one account and workspace. */
export function InlineAnswerDraftsProvider({ children }: { children: ReactNode }) {
  const state = useState<Sessions>(() => new Map());
  const [, setSessions] = state;
  useEffect(() => {
    const reset = () => setSessions(new Map());
    window.addEventListener(RECOVERY_PRINCIPAL_CHANGED, reset);
    return () => window.removeEventListener(RECOVERY_PRINCIPAL_CHANGED, reset);
  }, [setSessions]);
  return <DraftContext.Provider value={state}>{children}</DraftContext.Provider>;
}

export function useDraftSessions() {
  // Standalone chat surfaces keep drafts only while mounted.
  const local = useState<Sessions>(() => new Map());
  return useContext(DraftContext) ?? local;
}
