"use client";

/**
 * Partners — IM-connected companions driven by the chat agent loop.
 *
 * List page: one card per partner, plus the groups they form. Groups are a
 * peer concept rather than a sub-page, so the whole roster — who you can talk
 * to alone and who you can convene — is visible in one place.
 */

import { FeaturePage, PageHeader, pageActionClass, pageGridClass } from '@/components/layout/FeaturePage'
import { useEffect, useState } from "react";
import Link from "next/link";
import { HeartHandshake, Loader2, Plus, Users, MessageCircle } from "lucide-react";
import { useTranslation } from "react-i18next";
import { listPartners, type PartnerInfo } from "@/lib/partners-api";
import { listPartnerGroups } from "@/lib/partner-groups-api";
import { formatRelativeTime } from "@/lib/relative-time";
import ChannelIcon from "@/components/partners/ChannelIcon";
import { useDiscussionModeLabel } from "@/components/partners/group/DiscussionModePicker";
import { CompanionEntry } from "@/components/partners/CompanionEntry";
import PartnerAvatar from "@/components/partners/PartnerAvatar";

function channelNames(partner: PartnerInfo): string[] {
  if (Array.isArray(partner.channels)) {
    return partner.channels.filter(
      (n) => n !== "send_progress" && n !== "send_tool_hints",
    );
  }
  return [];
}

function useDirectoryList<T>(load: () => Promise<T[]>) {
  const [state, setState] = useState({ rows: [] as T[], loading: true, failed: false })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let cancelled = false
    void load()
      .then(rows => {
        if (!cancelled) setState({ rows, loading: false, failed: false })
      })
      .catch(() => {
        if (!cancelled) setState(current => ({ ...current, loading: false, failed: true }))
      })
    return () => {
      cancelled = true
    }
  }, [load, attempt])

  function retry() {
    setState(current => ({ ...current, loading: true }))
    setAttempt(current => current + 1)
  }

  return { ...state, retry }
}

function DirectoryLoadError({
  message,
  retryLabel,
  onRetry,
}: {
  message: string
  retryLabel: string
  onRetry: () => void
}) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border)] p-4"
    >
      <p className="text-[12.5px] text-[var(--foreground)]">{message}</p>
      <button type="button" onClick={onRetry} className={pageActionClass("secondary")}>
        {retryLabel}
      </button>
    </div>
  )
}

export default function PartnersPage() {
  const modeLabel = useDiscussionModeLabel();
  const { t, i18n } = useTranslation();
  // Anyone may build partners of their own; an admin may also assign theirs to
  // other people. The list returns both — the caller's own partners in full and
  // assigned ones as identity cards — so there is one source either way.
  const partnerList = useDirectoryList(listPartners);
  const groupList = useDirectoryList(listPartnerGroups);
  const partners = partnerList.rows.filter(
    (partner) => !partner.is_companion && partner.soul_origin?.type !== "companion",
  );
  const groups = groupList.rows;
  const loading = partnerList.loading || groupList.loading;
  const anyAssigned = partners.some((partner) => partner.can_manage === false);
  // A group needs at least two members, so the entry point stays inert until
  // there is something to convene.
  const canFormGroup = !partnerList.failed && !partnerList.loading && partners.length >= 2;

  useEffect(() => {
    if (loading) return;
    const revealDirectorySection = () => {
      const section = window.location.hash.slice(1);
      if (section === "groups" || section === "partners") {
        document.getElementById(section)?.scrollIntoView({ block: "start" });
      }
    };
    revealDirectorySection();
    window.addEventListener("hashchange", revealDirectorySection);
    return () => window.removeEventListener("hashchange", revealDirectorySection);
  }, [loading]);

  return (
    <FeaturePage>
      <PageHeader
        icon={MessageCircle}
        titleId="partners"
        title={t("Partners")}
        description={anyAssigned
          ? t("Your companions, plus the ones shared with you — each with its own soul, library, and channels.")
          : t("Companions with their own soul, library, and channels — reachable from your IM apps.")}
        action={
        <Link
          href="/partners/new"
          className={pageActionClass()}
        >
          <Plus className="h-3.5 w-3.5" />
          {t("New partner")}
        </Link>
        }
      />

      <CompanionEntry />

      {partnerList.loading ? (
        <div className="flex min-h-[320px] items-center justify-center" role="status">
          <Loader2 aria-hidden className="h-5 w-5 animate-spin text-[var(--muted-foreground)]" />
          <span className="sr-only">{t("Loading...")}</span>
        </div>
      ) : partnerList.failed ? (
        <DirectoryLoadError
          message={t("Could not load partners")}
          retryLabel={t("Retry")}
          onRetry={partnerList.retry}
        />
      ) : partners.length === 0 ? (
        <div className="flex min-h-[360px] flex-col items-center justify-center rounded-2xl border border-dashed border-[var(--border)] text-center">
          <HeartHandshake
            className="mb-3 h-8 w-8 text-[var(--muted-foreground)]"
            strokeWidth={1.5}
          />
          <p className="text-[14px] font-medium text-[var(--foreground)]">
            {t("No partners yet")}
          </p>
          <p className="mt-1.5 max-w-sm text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
            {t(
              "Create a partner, give it a soul and a slice of your library, then talk to it here or from Feishu, Telegram, Slack and more.",
            )}
          </p>
          <Link
            href="/partners/new"
            className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3.5 py-2 text-[12.5px] font-medium text-[var(--primary-foreground)]"
          >
            <Plus className="h-3.5 w-3.5" />
            {t("Create your first partner")}
          </Link>
        </div>
      ) : (
        <div className={pageGridClass(2)}>
          {partners.map((partner) => {
            const channels = channelNames(partner);
            return (
              <Link
                key={partner.partner_id}
                href={`/partners/${encodeURIComponent(partner.partner_id)}`}
                className="group flex items-start gap-3 rounded-2xl border border-[var(--border)] p-4 text-left transition-colors hover:border-[var(--ring)]"
              >
                <PartnerAvatar
                  name={partner.name}
                  emoji={partner.emoji}
                  color={partner.color}
                  image={partner.avatar}
                  size={42}
                />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-[14px] font-medium text-[var(--foreground)]">
                      {partner.name}
                    </span>
                    <span className="inline-flex shrink-0 items-center gap-1 text-[10px] text-[var(--muted-foreground)]">
                      <span
                        aria-hidden
                        className={`h-1.5 w-1.5 rounded-full ${
                          partner.running ? "bg-emerald-500" : "bg-[var(--border)]"
                        }`}
                      />
                      {partner.running ? t("Running") : t("Stopped")}
                    </span>
                    {partner.can_manage === false ? (
                      <span className="shrink-0 rounded-full bg-[var(--muted)] px-1.5 py-0.5 text-[10.5px] text-[var(--muted-foreground)]">
                        {t("Shared with you")}
                      </span>
                    ) : null}
                  </div>
                  {partner.description ? (
                    <p className="mt-0.5 line-clamp-2 text-[12px] leading-relaxed text-[var(--muted-foreground)]">
                      {partner.description}
                    </p>
                  ) : null}
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    {channels.length > 0 ? (
                      channels.map((channel) => (
                        <span
                          key={channel}
                          className="inline-flex items-center gap-1 rounded-full bg-[var(--muted)] px-2 py-0.5 text-[11px] text-[var(--muted-foreground)]"
                        >
                          <ChannelIcon name={channel} size={11} />
                          {channel}
                        </span>
                      ))
                    ) : (
                      <span className="text-[11px] text-[var(--muted-foreground)]">
                        {t("No channels connected")}
                      </span>
                    )}
                  </div>
                </div>
              </Link>
            );
          })}
        </div>
      )}

      {partners.length > 0 || groups.length > 0 || groupList.failed || (partnerList.failed && groupList.loading) ? (
        <section id="groups" className="mt-9 scroll-mt-7 border-t border-[var(--border)] pt-7">
          <PageHeader
            level={2}
            title={t("Groups")}
            description={t("Ask several Partners at once and compare how they differ.")}
            action={canFormGroup ? (
              <Link
                href="/partners/groups/new"
                className={pageActionClass('secondary')}
              >
                <Plus className="h-3.5 w-3.5" />
                {t("New group")}
              </Link>
            ) : null}
          />

          {groupList.loading ? (
            <div className="flex justify-center py-5" role="status">
              <Loader2 aria-hidden className="h-5 w-5 animate-spin text-[var(--muted-foreground)]" />
              <span className="sr-only">{t("Loading...")}</span>
            </div>
          ) : groupList.failed ? (
            <DirectoryLoadError
              message={t("Could not load partner groups")}
              retryLabel={t("Retry")}
              onRetry={groupList.retry}
            />
          ) : groups.length === 0 ? (
            <div className="flex items-center gap-3 rounded-2xl border border-dashed border-[var(--border)] px-4 py-5">
              <Users
                className="h-6 w-6 shrink-0 text-[var(--muted-foreground)]"
                strokeWidth={1.5}
              />
              <p className="text-[12px] leading-relaxed text-[var(--muted-foreground)]">
                {canFormGroup
                  ? t(
                      "Bring two or more Partners together — they share the conversation but reason on their own.",
                    )
                  : t("Create one more Partner to form your first group.")}
              </p>
            </div>
          ) : (
            <div className={pageGridClass(2)}>
              {groups.map((group) => (
                <Link
                  key={group.group_id}
                  href={`/partners/groups/${encodeURIComponent(group.group_id)}`}
                  className="group flex items-start gap-3 rounded-2xl border border-[var(--border)] p-4 text-left transition-colors hover:border-[var(--ring)]"
                >
                  <div
                    className="flex h-[42px] w-[42px] shrink-0 items-center justify-center rounded-2xl text-xl"
                    style={{
                      backgroundColor: `${group.color}2e`,
                      color: group.color,
                    }}
                  >
                    {group.emoji || "👥"}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[14px] font-medium text-[var(--foreground)]">
                      {group.name}
                    </div>
                    {group.description ? (
                      <p className="mt-0.5 line-clamp-2 text-[12px] leading-relaxed text-[var(--muted-foreground)]">
                        {group.description}
                      </p>
                    ) : null}
                    <div className="mt-2 flex items-center gap-2">
                      <div className="flex -space-x-1.5">
                        {group.members.slice(0, 5).map((member) => (
                          <PartnerAvatar
                            key={member.partner_id}
                            name={member.name}
                            emoji={member.emoji}
                            color={member.color}
                            image={member.avatar}
                            size={20}
                            className="ring-2 ring-[var(--background)]"
                          />
                        ))}
                      </div>
                      <span className="truncate text-[11px] text-[var(--muted-foreground)]">
                        {t("{{count}} members", {
                          count: group.member_ids.length,
                        })}
                        {" · "}
                        {modeLabel(group.discussion_mode)}
                        {group.updated_at
                          ? ` · ${formatRelativeTime(
                              Date.parse(group.updated_at) / 1000,
                              i18n.language,
                            )}`
                          : ""}
                      </span>
                    </div>
                  </div>
                </Link>
              ))}
            </div>
          )}
        </section>
      ) : null}
    </FeaturePage>
  );
}
