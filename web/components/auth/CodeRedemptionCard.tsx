"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { KeyRound } from "lucide-react";
import { useTranslation } from "react-i18next";
import { normalizeInternalReturnPath } from "@/shared/auth/return-url";

export interface CodeRedemptionCardProps {
  title: string;
  inputId: string;
  inputLabel: string;
  submitLabel: string;
  workingLabel: string;
  onRedeem: (code: string) => Promise<void>;
  autoRedeem?: boolean;
  banner?: ReactNode;
}

export function CodeRedemptionCard({
  title,
  inputId,
  inputLabel,
  submitLabel,
  workingLabel,
  onRedeem,
  autoRedeem = true,
  banner,
}: CodeRedemptionCardProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { t } = useTranslation();
  const next = normalizeInternalReturnPath(searchParams.get("next"));
  const initialCode = searchParams.get("code")?.trim() ?? "";
  const [manualCode, setManualCode] = useState(initialCode);
  const [status, setStatus] = useState<"idle" | "working" | "error">("idle");
  const [error, setError] = useState("");
  const started = useRef(false);

  const finish = useCallback(
    async (code: string) => {
      const cleaned = code.trim();
      if (!cleaned) {
        setStatus("error");
        setError(t("Pairing code is required."));
        return;
      }
      setStatus("working");
      setError("");
      try {
        await onRedeem(cleaned);
        router.replace(next);
      } catch (err) {
        setStatus("error");
        setError(err instanceof Error ? err.message : String(err));
      }
    },
    [next, onRedeem, router, t],
  );

  useEffect(() => {
    const code = searchParams.get("code")?.trim() ?? "";
    if (typeof window !== "undefined") {
      window.history.replaceState(null, "", window.location.pathname);
    }
    if (!code || !autoRedeem || started.current) return;
    const timer = window.setTimeout(() => {
      // Effect cleanup may cancel this deferred start before it runs.
      // Mark the exchange as started only when it actually begins.
      started.current = true;
      void finish(code);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [autoRedeem, finish, searchParams]);

  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--background)] px-4 py-8">
      <div className="w-full max-w-sm rounded-2xl border border-[var(--border)] bg-[var(--card)] p-7 shadow-sm">
        <div className="flex items-center gap-2.5">
          <KeyRound size={18} className="text-[var(--primary)]" />
          <h1 className="text-lg font-semibold text-[var(--foreground)]">
            {title}
          </h1>
        </div>
        {banner ? <div className="mt-4">{banner}</div> : null}
        {status === "working" ? (
          <p className="mt-4 text-sm text-[var(--muted-foreground)]">
            {workingLabel}
          </p>
        ) : (
          <form
            className="mt-5 space-y-3"
            onSubmit={(event) => {
              event.preventDefault();
              void finish(manualCode);
            }}
          >
            <label
              htmlFor={inputId}
              className="block text-sm font-medium text-[var(--foreground)]"
            >
              {inputLabel}
            </label>
            <input
              id={inputId}
              value={manualCode}
              onChange={(event) => setManualCode(event.target.value)}
              autoComplete="one-time-code"
              spellCheck={false}
              className="w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-2 font-mono text-sm text-[var(--foreground)] outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
            <button
              type="submit"
              className="w-full rounded-lg bg-[var(--primary)] px-3.5 py-2 text-sm font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90"
            >
              {submitLabel}
            </button>
          </form>
        )}
        {status === "error" && (
          <p
            role="alert"
            className="mt-4 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-600 dark:text-red-400"
          >
            {error}
          </p>
        )}
      </div>
    </main>
  );
}
