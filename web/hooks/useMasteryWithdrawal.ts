"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { parseGrade, type MasteryGradeResult } from "@/lib/mastery-question";

interface Candidate {
  question_id: string;
  attempt_id: string;
  loses_pass: boolean;
}

interface Status {
  path_id: string;
  path_revision: number;
  candidate: Candidate | null;
  withdrawn: string[];
  receipts?: Record<string, unknown>;
  retired?: string[];
  pending_sync: Record<string, string>;
}

export interface CardWithdrawal {
  withdrawn: boolean;
  retired?: boolean;
  receipt?: MasteryGradeResult | null;
  pendingSync?: boolean;
  losesPass?: boolean;
  confirm?: () => Promise<void>;
}

async function withdraw(pathId: string, candidate: Candidate) {
  const { masteryJson } = await import("@/lib/learning-api");
  return masteryJson<Status>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/withdraw-answer`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question_id: candidate.question_id,
        attempt_id: candidate.attempt_id,
        acknowledge_loss: candidate.loses_pass,
      }),
    },
    "withdraw answer",
  );
}

/** One authoritative lookup per conversation, including grades from earlier turns. */
export function useMasteryWithdrawal(
  sessionId: string | null | undefined,
  pathId: string | undefined,
  revision: number | undefined,
  hasCard: boolean,
  streaming: boolean,
  onWithdrawal?: () => void,
) {
  const key = pathId
    ? `path_id=${encodeURIComponent(pathId)}`
    : sessionId
      ? `session_id=${encodeURIComponent(sessionId)}`
      : "";
  const [snapshot, setSnapshot] = useState<{ key: string; status: Status }>();
  // Focus refreshes and POSTs for the same path can finish in either order.
  // Only switching routes invalidates a request. Revisions order responses.
  const generation = useRef(0);
  const syncing = useRef<number | null>(null);
  useEffect(() => {
    generation.current++;
  }, [key]);
  const save = useCallback(
    (status: Status, request: number) => {
      if (request !== generation.current) return;
      setSnapshot((old) => {
        if (old?.key !== key || old.status.path_id !== status.path_id)
          return { key, status };
        if (old.status.path_revision > status.path_revision) return old;
        // A later submission changes eligibility, but its response omits the
        // previous grade. Keep that card settled even across chat sessions.
        const receipts = { ...old.status.receipts, ...status.receipts };
        return { key, status: { ...status, receipts } };
      });
    },
    [key],
  );

  const refresh = useCallback(async () => {
    const request = generation.current;
    const { masteryJson } = await import("@/lib/learning-api");
    const status = await masteryJson<Status | null>(
      `/api/mastery-paths/withdrawals?${key}`,
      {
        cache: "no-store",
      },
    );
    if (!status || request !== generation.current) return;
    save(status, request);
    // The server accepts only one mutation per path at a time. Do not
    // block the confirmed grade change on delivery to the notebook.
    if (syncing.current !== request) {
      syncing.current = request;
      const retryPending = async () => {
        for (const [question_id, attempt_id] of Object.entries(
          status.pending_sync,
        )) {
          if (request !== generation.current) return;
          try {
            const next = await withdraw(status.path_id, {
              question_id,
              attempt_id,
              loses_pass: false,
            });
            save(next, request);
          } catch {
            // Keep this receipt pending for the next focus or reconnect.
          }
        }
      };
      void retryPending().finally(() => {
        if (syncing.current === request) syncing.current = null;
      });
    }
    return status;
  }, [key, save]);

  useEffect(() => {
    if (!key || !hasCard || streaming) return;
    const load = () => {
      void refresh().catch(() => undefined);
    };
    load();
    window.addEventListener("focus", load);
    window.addEventListener("online", load);
    return () => {
      window.removeEventListener("focus", load);
      window.removeEventListener("online", load);
    };
  }, [refresh, hasCard, key, revision, streaming]);

  const status = snapshot?.key === key ? snapshot.status : undefined;
  return useCallback(
    (id: string): CardWithdrawal | undefined => {
      if (!status) return;
      if (status.retired?.includes(id))
        return { withdrawn: false, retired: true };
      const receipt = parseGrade(status.receipts?.[id]);
      if (status.withdrawn.includes(id)) {
        return {
          withdrawn: true,
          receipt,
          pendingSync: Boolean(status.pending_sync[id]),
        };
      }
      const candidate = status.candidate;
      if (candidate?.question_id !== id)
        return receipt ? { withdrawn: false, receipt } : undefined;
      if (streaming || (revision ?? 0) > status.path_revision)
        return { withdrawn: false, receipt };
      return {
        withdrawn: false,
        receipt,
        losesPass: candidate.loses_pass,
        confirm: async () => {
          const request = generation.current;
          try {
            save(await withdraw(status.path_id, candidate), request);
          } catch (error) {
            // A lost POST response can still mean the transaction committed.
            if (
              request !== generation.current ||
              !(await refresh())?.withdrawn.includes(id)
            )
              throw error;
          }
          if (request === generation.current) onWithdrawal?.();
        },
      };
    },
    [status, streaming, revision, refresh, save, onWithdrawal],
  );
}
