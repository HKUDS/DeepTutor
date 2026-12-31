"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { migrateWatchingSession } from "@/lib/session-api";
import { sessionRoute } from "@/lib/mastery-session";
import { READING_HOME } from "@/lib/learning-routes";
import { scopedUrl } from "@/lib/workspace-scope";

export default function LegacyWatchingSession({ sessionId }: { sessionId: string }) {
  const router = useRouter();
  const { t } = useTranslation();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let cancelled = false;
    migrateWatchingSession(sessionId).then(session => {
      if (!cancelled) router.replace(sessionRoute({ ...session, message_count: session.messages.length, last_message: session.messages.at(-1)?.content ?? "" }), { scroll: false });
    }).catch(() => {
      // The raw HTTP failure ("Request failed: 404") is an implementation
      // detail; a learner who followed an old link only needs a way forward.
      if (!cancelled) setError(t("Could not load this section."));
    });
    return () => { cancelled = true; };
  }, [sessionId, router, retry, t]);
  return (
    <div
      className="flex h-full flex-col items-center justify-center gap-4 px-6 text-center"
      role={error ? "alert" : "status"}
    >
      <p className="text-sm font-medium text-[var(--foreground)]">
        {error || t("Loading…")}
      </p>
      {error && (
        <div className="flex flex-wrap items-center justify-center gap-2">
          <button
            type="button"
            className="inline-flex h-10 items-center rounded-xl bg-[var(--primary)] px-4 text-xs font-semibold text-[var(--primary-foreground)]"
            onClick={() => { setError(""); setRetry(value => value + 1); }}
          >
            {t("Retry")}
          </button>
          <Link
            href={scopedUrl(READING_HOME)}
            className="inline-flex h-10 items-center rounded-xl px-4 text-xs font-medium text-[var(--muted-foreground)] hover:bg-[var(--muted)]"
          >
            {t("Back to library")}
          </Link>
        </div>
      )}
    </div>
  );
}
