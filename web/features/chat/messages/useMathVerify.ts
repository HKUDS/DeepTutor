"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiFetch } from "@/shared/api/client";
import { notify } from "@/lib/notifications";
import type { MessageId } from "@/lib/message-branches";
import { isPersistedMessageId } from "@/lib/optimistic-id";
import type { MathVerifyRecord } from "@/lib/math-verify-types";

interface MathVerifyApiResponse {
  session_id: string;
  message_id: string;
  math_verify: MathVerifyRecord | null;
  show_undecidable?: boolean;
}

const INITIAL_POLL_DELAY_MS = 1000;
const MAX_POLL_DELAY_MS = 8000;
const POLL_REQUEST_TIMEOUT_MS = 15_000;
const MAX_CONSECUTIVE_ERRORS = 5;

function isInFlightStatus(status: string | undefined): boolean {
  return status === "pending" || status === "running";
}

export interface UseMathVerifyResult {
  record: MathVerifyRecord | null;
  showUndecidable: boolean;
  isPolling: boolean;
  pollingPaused: boolean;
  resumePolling: () => void;
  isTriggering: boolean;
  moduleUnavailable: boolean;
  triggerVerify: () => Promise<void>;
}

export function useMathVerify(
  sessionId: string | null | undefined,
  messageId: MessageId | undefined,
  initialRecord?: MathVerifyRecord | null,
): UseMathVerifyResult {
  const { t } = useTranslation();
  const [record, setRecord] = useState<MathVerifyRecord | null>(
    initialRecord ?? null,
  );
  const [showUndecidable, setShowUndecidable] = useState<boolean>(false);
  const [isTriggering, setIsTriggering] = useState<boolean>(false);
  const [pollingPaused, setPollingPaused] = useState(false);
  const [moduleUnavailable, setModuleUnavailable] = useState<boolean>(false);

  // The chat list may reuse a row for a different branch or session.
  // Reset before rendering its children, even when both records are absent.
  const identity = JSON.stringify([sessionId, messageId]);
  const [previousIdentity, setPreviousIdentity] = useState(identity);
  const propKey = initialRecord
    ? [
        initialRecord.status,
        initialRecord.updated_at ?? 0,
        initialRecord.items?.length ?? 0,
      ].join(":")
    : "";
  const [previousPropKey, setPreviousPropKey] = useState(propKey);
  if (identity !== previousIdentity) {
    setPreviousIdentity(identity);
    setShowUndecidable(false);
    setIsTriggering(false);
    setModuleUnavailable(false);
  }
  if (identity !== previousIdentity || propKey !== previousPropKey) {
    setPreviousPropKey(propKey);
    setPollingPaused(false);
    setRecord(initialRecord ?? null);
  }

  const manualRequest = useRef<AbortController | null>(null);
  useEffect(() => {
    return () => {
      manualRequest.current?.abort();
      manualRequest.current = null;
    };
  }, [identity]);

  const canQuery =
    Boolean(sessionId) && isPersistedMessageId(messageId) && !moduleUnavailable;

  const shouldPoll =
    canQuery && !pollingPaused && isInFlightStatus(record?.status);

  // Exponential backoff polling while status is `pending` or `running`
  useEffect(() => {
    if (!shouldPoll || !sessionId || !isPersistedMessageId(messageId)) {
      return;
    }

    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let request: AbortController | undefined;
    let failures = 0;
    let delay = INITIAL_POLL_DELAY_MS;

    const encodedSid = encodeURIComponent(sessionId);
    const encodedMid = encodeURIComponent(String(messageId));
    const endpoint = `/api/sessions/${encodedSid}/messages/${encodedMid}/math-verify`;

    const pollOnce = async () => {
      if (cancelled) return;
      // Only the server decides when a job has expired. Lost connectivity
      // pauses GETs without replacing a possibly healthy job with a new POST.
      const controller = new AbortController();
      request = controller;
      const timeout = setTimeout(
        () => controller.abort(),
        POLL_REQUEST_TIMEOUT_MS,
      );
      let receivedStatus = false;
      try {
        const res = await apiFetch(endpoint, {
          method: "GET",
          signal: controller.signal,
        });
        if (cancelled) return;

        if (res.ok) {
          const data = (await res.json()) as MathVerifyApiResponse;
          if (cancelled) return;
          if (typeof data.show_undecidable === "boolean") {
            setShowUndecidable(data.show_undecidable);
          }
          if (data.math_verify) {
            receivedStatus = true;
            setRecord(data.math_verify);
            if (!isInFlightStatus(data.math_verify.status)) {
              return;
            }
          }
        }
      } catch {
        // Network errors and aborted requests use the same retry policy.
      } finally {
        clearTimeout(timeout);
      }

      if (!cancelled) {
        failures = receivedStatus ? 0 : failures + 1;
        if (failures >= MAX_CONSECUTIVE_ERRORS) {
          setPollingPaused(true);
          return;
        }
        const nextDelay = delay;
        delay = Math.min(MAX_POLL_DELAY_MS, delay * 2);
        timer = setTimeout(() => {
          void pollOnce();
        }, nextDelay);
      }
    };

    timer = setTimeout(() => {
      void pollOnce();
    }, INITIAL_POLL_DELAY_MS);

    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
      request?.abort();
    };
  }, [shouldPoll, sessionId, messageId]);

  // If a loaded message already has undecidable items (e.g. after page reload),
  // fetch the lightweight GET endpoint once so `show_undecidable` reflects user settings.
  useEffect(() => {
    if (
      !canQuery ||
      !sessionId ||
      !isPersistedMessageId(messageId) ||
      record?.status !== "done" ||
      !(record.summary?.undecidable && record.summary.undecidable > 0)
    ) {
      return;
    }
    const controller = new AbortController();
    const encodedSid = encodeURIComponent(sessionId);
    const encodedMid = encodeURIComponent(String(messageId));
    void apiFetch(
      `/api/sessions/${encodedSid}/messages/${encodedMid}/math-verify`,
      {
        method: "GET",
        signal: controller.signal,
      },
    )
      .then(async (res) => {
        if (!res.ok || controller.signal.aborted) return;
        const data = (await res.json()) as MathVerifyApiResponse;
        if (
          !controller.signal.aborted &&
          typeof data.show_undecidable === "boolean"
        ) {
          setShowUndecidable(data.show_undecidable);
        }
      })
      .catch(() => {});
    return () => controller.abort();
  }, [
    canQuery,
    sessionId,
    messageId,
    record?.status,
    record?.summary?.undecidable,
  ]);

  const triggerVerify = useCallback(async () => {
    if (!sessionId || !isPersistedMessageId(messageId) || isTriggering) {
      return;
    }
    const controller = new AbortController();
    manualRequest.current?.abort();
    manualRequest.current = controller;
    setIsTriggering(true);
    try {
      const encodedSid = encodeURIComponent(sessionId);
      const encodedMid = encodeURIComponent(String(messageId));
      const res = await apiFetch(
        `/api/sessions/${encodedSid}/messages/${encodedMid}/math-verify`,
        {
          method: "POST",
          signal: controller.signal,
        },
      );
      if (controller.signal.aborted) return;
      if (res.status === 404 || res.status === 503) {
        setModuleUnavailable(true);
        notify(t("mathVerify.unavailable"), { tone: "info" });
        return;
      }
      if (!res.ok) {
        notify(t("mathVerify.triggerFailed"), { tone: "error" });
        return;
      }
      const data = (await res.json()) as MathVerifyApiResponse;
      if (controller.signal.aborted) return;
      if (typeof data.show_undecidable === "boolean") {
        setShowUndecidable(data.show_undecidable);
      }
      if (data.math_verify) {
        setRecord(data.math_verify);
        if (
          data.math_verify.status === "done" &&
          (!data.math_verify.items || data.math_verify.items.length === 0)
        ) {
          notify(t("mathVerify.noVerifiableFormulas"), { tone: "info" });
        }
      }
    } catch {
      if (!controller.signal.aborted) {
        notify(t("mathVerify.triggerFailed"), { tone: "error" });
      }
    } finally {
      if (!controller.signal.aborted) {
        manualRequest.current = null;
        setIsTriggering(false);
      }
    }
  }, [sessionId, messageId, isTriggering, t]);

  return {
    record,
    showUndecidable,
    isPolling: shouldPoll,
    pollingPaused,
    resumePolling: () => setPollingPaused(false),
    isTriggering,
    moduleUnavailable,
    triggerVerify,
  };
}
