"use client";

import type { ReactNode } from "react";
import { AlertCircle, type LucideIcon } from "lucide-react";

/**
 * The shared shell for a resource the assistant puts in front of the user:
 * what it is, who made it, why it matters, and what can be done with it.
 *
 * It holds no behaviour. A caller passes its actions, and optionally content
 * that opens inside the card.
 */
export function ResourceCard({
  icon: Icon,
  coverUrl,
  kind,
  title,
  meta,
  summary,
  tags = [],
  actions,
  error,
  children,
}: {
  icon: LucideIcon;
  /** A preview image; the icon stands in when there is none. */
  coverUrl?: string;
  kind: string;
  title: string;
  meta?: ReactNode;
  summary?: string;
  tags?: string[];
  actions?: ReactNode;
  error?: string;
  children?: ReactNode;
}) {
  return (
    <article
      aria-label={title}
      className="overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--card)] shadow-[0_1px_2px_rgba(0,0,0,0.04),0_4px_14px_rgba(0,0,0,0.04)]"
    >
      <div className="flex flex-wrap items-start gap-x-3 gap-y-3 p-3.5 sm:flex-nowrap">
        <div className="relative flex h-11 w-11 shrink-0 items-center justify-center overflow-hidden rounded-xl bg-[color-mix(in_srgb,var(--primary)_10%,transparent)] text-[var(--primary)]">
          <Icon size={18} strokeWidth={1.7} aria-hidden />
          {coverUrl ? (
            // eslint-disable-next-line @next/next/no-img-element -- remote hub preview, no optimizer
            <img
              src={coverUrl}
              alt=""
              loading="lazy"
              referrerPolicy="no-referrer"
              onError={(event) => {
                event.currentTarget.hidden = true;
              }}
              className="absolute inset-0 h-full w-full object-cover"
            />
          ) : null}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-baseline gap-2">
            <h4 className="m-0 truncate text-[13.5px] font-semibold leading-snug text-[var(--foreground)]">
              {title}
            </h4>
            <span className="shrink-0 text-[10.5px] text-[var(--muted-foreground)]">
              {kind}
            </span>
          </div>
          {summary ? (
            <p className="m-0 mt-0.5 line-clamp-2 text-[12px] leading-relaxed text-[var(--muted-foreground)]">
              {summary}
            </p>
          ) : null}
          {meta ? (
            <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-[var(--muted-foreground)]">
              {meta}
            </div>
          ) : null}
          {/* The EduHub site's own tag look, colours included. */}
          {tags.length ? (
            <div className="mt-2 flex gap-1.5 overflow-hidden [mask-image:linear-gradient(to_right,#000_88%,transparent)]">
              {tags.map((tag) => (
                <span
                  key={tag}
                  className="shrink-0 whitespace-nowrap rounded-md bg-[rgba(77,143,191,0.09)] px-2 py-0.5 text-[11.5px] font-medium leading-[1.4] text-[#2b648c] dark:bg-[rgba(123,190,234,0.13)] dark:text-[#9fd0f2]"
                >
                  #{tag}
                </span>
              ))}
            </div>
          ) : null}
          {error ? (
            <p
              role="alert"
              className="m-0 mt-2 flex items-start gap-1.5 break-words text-[11.5px] leading-relaxed text-[var(--destructive)]"
            >
              <AlertCircle size={13} className="mt-[2px] shrink-0" aria-hidden />
              {error}
            </p>
          ) : null}
        </div>
        {actions ? (
          <div className="flex shrink-0 items-center gap-2 max-sm:w-full max-sm:pl-14">
            {actions}
          </div>
        ) : null}
      </div>
      {children}
    </article>
  );
}

/** The card's one main action. `quiet` is for a step that is not the point. */
export function ResourceCardButton({
  quiet = false,
  ...props
}: { quiet?: boolean } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      {...props}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-3 py-1.5 text-[11.5px] font-medium transition disabled:cursor-default disabled:opacity-60 ${
        quiet
          ? "border border-[var(--border)] text-[var(--foreground)] hover:bg-[var(--muted)]"
          : "bg-[var(--primary)] text-[var(--primary-foreground)] hover:opacity-90"
      }`}
    />
  );
}
