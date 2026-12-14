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
const MAX_POLL_TOTAL_MS = 60_000;

function isInFlightStatus(status: string | undefined): boolean {
  return status === "pending" || status === "running";
}

export interface UseMathVerifyResult {
  record: MathVerifyRecord | null;
  showUndecidable: boolean;
  isPolling: boolean;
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
  const [moduleUnavailable, setModuleUnavailable] = useState<boolean>(false);

  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // Sync prop updates only when the upstream record's semantic content actually
  // changes (e.g. post-DONE session_meta arrival or session switch), so locally
  // polled progress (`running` / `done`) is never overwritten by a stale `pending` prop.
  const lastSyncedPropKeyRef = useRef<string>(
    initialRecord
      ? `${initialRecord.status}:${initialRecord.updated_at ?? 0}:${initialRecord.items?.length ?? 0}`
      : "",
  );
  useEffect(() => {
    const nextKey = initialRecord
      ? `${initialRecord.status}:${initialRecord.updated_at ?? 0}:${initialRecord.items?.length ?? 0}`
      : "";
    if (nextKey === lastSyncedPropKeyRef.current) {
      return;
    }
    lastSyncedPropKeyRef.current = nextKey;
    setRecord(initialRecord ?? null);
  }, [initialRecord]);

  const canQuery =
    Boolean(sessionId) && isPersistedMessageId(messageId) && !moduleUnavailable;

  const shouldPoll = canQuery && isInFlightStatus(record?.status);

  // Exponential backoff polling while status is `pending` or `running`
  useEffect(() => {
    if (!shouldPoll || !sessionId || !isPersistedMessageId(messageId)) {
      return;
    }

    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const controller = new AbortController();
    const startedAt = Date.now();
    let delay = INITIAL_POLL_DELAY_MS;

    const encodedSid = encodeURIComponent(sessionId);
    const encodedMid = encodeURIComponent(String(messageId));
    const endpoint = `/api/sessions/${encodedSid}/messages/${encodedMid}/math-verify`;

    const pollOnce = async () => {
      if (cancelled) return;
      if (Date.now() - startedAt > MAX_POLL_TOTAL_MS) {
        if (!cancelled && mountedRef.current) {
          setRecord((prev) =>
            prev && isInFlightStatus(prev.status)
              ? { ...prev, status: "failed", error: "poll_timeout" }
              : prev,
          );
        }
        return;
      }

      try {
        const res = await apiFetch(endpoint, {
          method: "GET",
          signal: controller.signal,
        });
        if (cancelled || !mountedRef.current) return;

        if (res.status === 404 || res.status === 503) {
          setModuleUnavailable(true);
          return;
        }
        if (res.ok) {
          const data = (await res.json()) as MathVerifyApiResponse;
          if (cancelled || !mountedRef.current) return;
          if (typeof data.show_undecidable === "boolean") {
            setShowUndecidable(data.show_undecidable);
          }
          if (data.math_verify) {
            setRecord(data.math_verify);
            if (!isInFlightStatus(data.math_verify.status)) {
              return;
            }
          }
        }
      } catch (err) {
        if (
          cancelled ||
          (err instanceof DOMException && err.name === "AbortError")
        ) {
          return;
        }
      }

      if (!cancelled && mountedRef.current) {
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
      controller.abort();
    };
  }, [shouldPoll, sessionId, messageId]);

  // If a loaded message already has undecidable items (e.g. after page reload),
  // fetch the lightweight GET endpoint once so `show_undecidable` reflects user settings.
  const fetchedSettingsRef = useRef(false);
  useEffect(() => {
    if (
      fetchedSettingsRef.current ||
      !canQuery ||
      !sessionId ||
      !isPersistedMessageId(messageId) ||
      record?.status !== "done" ||
      !(record.summary?.undecidable && record.summary.undecidable > 0)
    ) {
      return;
    }
    fetchedSettingsRef.current = true;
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
        if (!res.ok || !mountedRef.current) return;
        const data = (await res.json()) as MathVerifyApiResponse;
        if (mountedRef.current && typeof data.show_undecidable === "boolean") {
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
    setIsTriggering(true);
    try {
      const encodedSid = encodeURIComponent(sessionId);
      const encodedMid = encodeURIComponent(String(messageId));
      const res = await apiFetch(
        `/api/sessions/${encodedSid}/messages/${encodedMid}/math-verify`,
        {
          method: "POST",
        },
      );
      if (!mountedRef.current) return;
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
      if (!mountedRef.current) return;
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
      if (mountedRef.current) {
        notify(t("mathVerify.triggerFailed"), { tone: "error" });
      }
    } finally {
      if (mountedRef.current) {
        setIsTriggering(false);
      }
    }
  }, [sessionId, messageId, isTriggering, t]);

  return {
    record,
    showUndecidable,
    isPolling: shouldPoll,
    isTriggering,
    moduleUnavailable,
    triggerVerify,
  };
}
