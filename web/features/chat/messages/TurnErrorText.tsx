"use client";

import { useTranslation } from "react-i18next";

const HTTP_STATUS = /\b(?:error code|status(?: code)?|HTTP)\s*[:=]?\s*([45]\d\d)\b/i;
/** ``Error code: 400 - …`` (the SDK) or ``[provider] HTTP 400 …`` (ours). */
const SDK_PREFIX = /^(?:\[[^\]]*\]\s*)?(?:error code:|HTTP)\s*[45]\d\d\b/i;
/** A JSON or Python object, escaped quotes included. */
const OBJECT = /\{\s*\\*['"]/;

/**
 * The HTTP status of an error nobody wrote for a reader, or ``""`` when it has
 * none. ``null`` means the text is a sentence and is shown as it is.
 */
export function rawErrorStatus(content: string): string | null {
  const text = content.trim();
  const status = HTTP_STATUS.exec(text)?.[1];
  if (SDK_PREFIX.test(text) || (status && OBJECT.test(text))) return status ?? "";
  return /^\[?\s*\{/.test(text) && OBJECT.test(text) ? "" : null;
}

/**
 * Why a turn failed. Raw upstream text moves into Details, once and unedited;
 * its place is taken by what is certain, without naming who is at fault.
 */
export function TurnErrorText({
  content,
  fallback,
  facts = [],
}: {
  content?: string | null;
  fallback: string;
  /** Provider, model, status and request id, for a bug report. */
  facts?: string[];
}) {
  const { t } = useTranslation();
  const status = content ? rawErrorStatus(content) : null;
  const raw = status !== null;
  return (
    <span className="min-w-0 flex-1 text-[12px] leading-[1.5] text-[var(--foreground)]">
      {raw ? (
        <>
          <span className="block">
            {status
              ? t("This reply stopped because a service returned an error (HTTP {{status}}). The cause isn't clear from this error alone.", { status })
              : t("This reply stopped because of an error. The cause isn't clear from this error alone.")}
          </span>
          <span className="block text-[var(--muted-foreground)]">
            {t("Sending the same message again may fail the same way, and may be billed again.")}
          </span>
        </>
      ) : (
        content || fallback
      )}
      {raw || facts.length > 0 ? (
        <details className="mt-1 text-[11px] text-[var(--muted-foreground)]">
          <summary className="w-fit cursor-pointer">{t("Details")}</summary>
          {facts.length > 0 ? (
            <code className="block select-text break-all pt-0.5">{facts.join(" · ")}</code>
          ) : null}
          {raw ? (
            <code className="block max-h-40 select-text overflow-y-auto whitespace-pre-wrap break-words pt-0.5">
              {content}
            </code>
          ) : null}
        </details>
      ) : null}
    </span>
  );
}
