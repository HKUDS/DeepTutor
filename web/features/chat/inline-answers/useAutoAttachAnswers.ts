"use client";

import { useEffect, useState } from "react";
import { apiFetch, apiUrl } from "@/shared/api/client";
import { CHAT_STARTERS_ENDPOINT } from "@/lib/chat-starters";
import { RECOVERY_PRINCIPAL_CHANGED } from "@/lib/recovery-principal";

/** Only an explicit, saved opt-in may put card text on the wire. */
export function useAutoAttachAnswers() {
  const [enabled, setEnabled] = useState(false);
  useEffect(() => {
    let current: AbortController | undefined;
    const refresh = async () => {
      current?.abort();
      const request = new AbortController();
      current = request;
      try {
        const response = await apiFetch(apiUrl(CHAT_STARTERS_ENDPOINT), {
          signal: request.signal,
        });
        const data = response.ok ? await response.json() : null;
        if (!request.signal.aborted) setEnabled(data?.settings?.auto_attach_answers === true);
      } catch {
        if (!request.signal.aborted) setEnabled(false);
      }
    };
    const reset = () => {
      setEnabled(false);
      void refresh();
    };
    void refresh();
    window.addEventListener(RECOVERY_PRINCIPAL_CHANGED, reset);
    window.addEventListener("focus", refresh);
    window.addEventListener("pageshow", refresh);
    return () => {
      current?.abort();
      window.removeEventListener(RECOVERY_PRINCIPAL_CHANGED, reset);
      window.removeEventListener("focus", refresh);
      window.removeEventListener("pageshow", refresh);
    };
  }, []);
  return enabled;
}
