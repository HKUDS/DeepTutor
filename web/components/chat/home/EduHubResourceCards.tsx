"use client";

import { memo, useEffect, useRef, useState } from "react";
import {
  Check,
  ChevronUp,
  Download,
  ExternalLink,
  Loader2,
  MousePointerClick,
  Play,
  Wand2,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import {
  fetchLessonHtml,
  reportedLessonHeight,
  withHeightReport,
  type EduHubResource,
  type EduHubResources,
} from "@/lib/eduhub-resources";
import { installSkillFromHub, listSkills } from "@/lib/skills-api";
import { HtmlFrame } from "@/components/common/HtmlFrame";
import { ResourceCard, ResourceCardButton } from "./ResourceCard";

function useResourceCopy(resource: EduHubResource) {
  const { t, i18n } = useTranslation();
  const zh = Boolean(i18n.language?.toLowerCase().startsWith("zh"));
  return {
    title: (zh && resource.nameZh) || resource.name,
    summary: (zh && resource.summaryZh) || resource.summary,
    tags: resource.tags,
    meta: (
      <>
        <span>{resource.ownerName}</span>
        {resource.webUrl ? (
          <a
            href={resource.webUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-inherit underline-offset-2 hover:text-[var(--foreground)] hover:underline"
          >
            {t("View on EduHub")}
            <ExternalLink size={10} aria-hidden />
          </a>
        ) : null}
      </>
    ),
  };
}

const LESSON_HEIGHT = 420;

/** The lesson itself, running in the answer and as tall as its content. */
function LessonStage({ resource, title }: { resource: EduHubResource; title: string }) {
  const { t } = useTranslation();
  const stage = useRef<HTMLDivElement>(null);
  const [attempt, setAttempt] = useState(0);
  const [html, setHtml] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [height, setHeight] = useState(LESSON_HEIGHT);

  useEffect(() => {
    const controller = new AbortController();
    fetchLessonHtml(resource.owner, resource.slug, controller.signal)
      .then((source) => {
        if (!controller.signal.aborted) setHtml(withHeightReport(source));
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [resource.owner, resource.slug, attempt]);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const frame = stage.current?.querySelector("iframe");
      if (!frame || event.source !== frame.contentWindow) return;
      // Fullscreen has its own layout; the lesson reports again on the way out.
      if (document.fullscreenElement) return;
      const reported = reportedLessonHeight(event.data);
      if (reported) setHeight(reported);
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  return (
    <div
      ref={stage}
      style={{ height }}
      className="max-h-[80vh] overflow-hidden border-t border-[var(--border)]"
    >
      {html !== null ? (
        <HtmlFrame title={title} html={html} />
      ) : failed ? (
        <div
          role="alert"
          className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center text-[12.5px] text-[var(--muted-foreground)]"
        >
          {t("This lesson could not be loaded.")}
          <ResourceCardButton
            quiet
            onClick={() => {
              setFailed(false);
              setAttempt((value) => value + 1);
            }}
          >
            {t("Retry")}
          </ResourceCardButton>
        </div>
      ) : (
        <div role="status" className="flex h-full items-center justify-center text-[var(--muted-foreground)]">
          <Loader2 size={18} className="animate-spin" aria-hidden />
          <span className="sr-only">{t("Loading...")}</span>
        </div>
      )}
    </div>
  );
}

function LessonCard({ resource }: { resource: EduHubResource }) {
  const { t } = useTranslation();
  const copy = useResourceCopy(resource);
  const [open, setOpen] = useState(false);
  return (
    <ResourceCard
      {...copy}
      icon={MousePointerClick}
      coverUrl={resource.previewUrl}
      kind={t("Interactive lesson")}
      actions={
        <ResourceCardButton quiet={open} aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? <ChevronUp size={13} aria-hidden /> : <Play size={12} aria-hidden />}
          {open ? t("Collapse") : t("Open")}
        </ResourceCardButton>
      }
    >
      {open ? <LessonStage resource={resource} title={copy.title} /> : null}
    </ResourceCard>
  );
}

function SkillCard({ resource }: { resource: EduHubResource }) {
  const { t } = useTranslation();
  const copy = useResourceCopy(resource);
  const [state, setState] = useState<"idle" | "installing" | "installed">("idle");
  const [error, setError] = useState("");

  // A reloaded conversation replays the offer, not what the user did with it.
  useEffect(() => {
    let alive = true;
    listSkills()
      .then((skills) => {
        const present = skills.some(
          (skill) => skill.name === resource.slug && skill.tags.includes("eduhub"),
        );
        if (alive && present) setState("installed");
      })
      .catch(() => {
        // Unknown is fine: installing again reports the conflict itself.
      });
    return () => {
      alive = false;
    };
  }, [resource.slug]);

  const install = async () => {
    setState("installing");
    setError("");
    try {
      // The hub is fixed here, so a card can never point at another registry.
      await installSkillFromHub(`eduhub:${resource.owner}/${resource.slug}`);
      setState("installed");
    } catch (reason) {
      setState("idle");
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  };

  return (
    <ResourceCard
      {...copy}
      icon={Wand2}
      kind={t("Skill")}
      error={error}
      actions={
        state === "installed" ? (
          <span role="status" className="inline-flex items-center gap-1.5 px-2 py-1.5 text-[11.5px] font-medium text-[var(--primary)]">
            <Check size={13} strokeWidth={2.2} aria-hidden />
            {t("Installed")}
          </span>
        ) : (
          <ResourceCardButton
            disabled={state === "installing"}
            aria-busy={state === "installing"}
            onClick={() => void install()}
          >
            {state === "installing" ? (
              <Loader2 size={12} className="animate-spin" aria-hidden />
            ) : (
              <Download size={12} aria-hidden />
            )}
            {t("Install")}
          </ResourceCardButton>
        )
      }
    />
  );
}

export const EduHubResourceCards = memo(function EduHubResourceCards({
  resources,
}: {
  resources: EduHubResources;
}) {
  return (
    <div className="mt-3 flex flex-col gap-2.5">
      {resources.items.map((resource) =>
        resource.kind === "interactive" ? (
          <LessonCard key={resource.id} resource={resource} />
        ) : (
          <SkillCard key={resource.id} resource={resource} />
        ),
      )}
    </div>
  );
});
