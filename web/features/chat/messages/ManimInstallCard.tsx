"use client";

import { useEffect, useState } from "react";
import { AlertCircle, Check } from "lucide-react";
import { useTranslation } from "react-i18next";

import { apiFetch } from "@/lib/api";

type InstallStatus = { permission: string; state: string };

export function ManimInstallCard({
  needTex,
  onRetry,
}: {
  needTex: boolean;
  onRetry?: () => void;
}) {
  const { t } = useTranslation();
  const [status, setStatus] = useState<InstallStatus>();
  const [starting, setStarting] = useState(false);
  const [requestFailed, setRequestFailed] = useState(false);
  const [checkAttempt, setCheckAttempt] = useState(0);
  const url = `/api/settings/manim-runtime?need_tex=${needTex}`;
  const jobRunning = status?.state === "installing";
  const installing = starting || jobRunning;
  const ready = status?.state === "ready" && !starting;

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const response = await apiFetch(url, {
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]),
          cache: "no-store",
        });
        if (!response.ok) throw new Error("Manim status unavailable");
        const next: InstallStatus = await response.json();
        if (controller.signal.aborted) return;
        setStatus(next);
        setRequestFailed(false);
        if (next.state === "installing") timer = setTimeout(refresh, 1000);
      } catch {
        if (controller.signal.aborted) return;
        setRequestFailed(true);
        timer = setTimeout(refresh, 3000);
      }
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [url, jobRunning, checkAttempt]);

  async function install() {
    setStarting(true);
    setRequestFailed(false);
    try {
      const response = await apiFetch(url, {
        method: "POST",
        headers: { "X-DeepTutor-Install": "manim" },
      });
      if (!response.ok) throw new Error("Manim installation unavailable");
      setStatus(await response.json());
    } catch {
      setRequestFailed(true);
    } finally {
      setStarting(false);
    }
  }

  const errors: Record<string, string> = {
    disk_space: t("There is not enough space to install the renderer."),
    permission_denied: t("DeepTutor cannot write to the renderer installation directory."),
    download_unavailable: t("The renderer download is unavailable for this release."),
    download_failed: t("The renderer download failed. Check the server’s network connection."),
    failed: t("The renderer could not be installed or verified."),
  };
  const installationError = errors[status?.state ?? ""];
  const failed = Boolean(installationError) || requestFailed;
  let message = t("Math animation requires the renderer component.");
  if (ready) message = t("Dependencies installed. Click Retry to generate the animation again.");
  else if (!installing) {
    if (installationError) message = installationError;
    else if (requestFailed) message = t("Could not install or check the renderer. Please try again.");
    else if (status?.permission === "admin") message = t("Ask your administrator to install the renderer.");
    else if (status?.permission === "module_missing") message = t("The Math Animator module must be enabled on this deployment.");
    else if (status?.permission === "external") message = t("Check the configured Manim environment and retry.");
  }

  const Icon = ready ? Check : AlertCircle;
  return (
    <div role="status" className="mt-3 flex w-full max-w-[min(520px,90%)] items-center gap-2 rounded-xl border px-3 py-2">
      <Icon className={`h-4 w-4 shrink-0 ${ready ? "text-green-600" : "text-[var(--destructive)]"}`} />
      <span className="min-w-0 flex-1 text-[12px] leading-[1.5]">{message}</span>
      {ready ? onRetry && (
        <button type="button" className="shrink-0 rounded-md px-2 py-1 text-xs hover:bg-[var(--muted)]" onClick={onRetry}>{t("Retry")}</button>
      ) : status?.permission === "allowed" ? (
        <button type="button" disabled={installing} className="shrink-0 rounded-md px-2 py-1 text-xs hover:bg-[var(--muted)] disabled:opacity-50" onClick={() => void install()}>
          {installing ? t("Installing renderer…") : failed ? t("Retry installation") : t("Install")}
        </button>
      ) : !status ? (
        <button
          type="button"
          disabled={!requestFailed}
          className="shrink-0 rounded-md px-2 py-1 text-xs hover:bg-[var(--muted)] disabled:opacity-50"
          onClick={() => {
            setRequestFailed(false);
            setCheckAttempt((attempt) => attempt + 1);
          }}
        >
          {requestFailed ? t("Retry") : t("Checking…")}
        </button>
      ) : status.permission !== "admin" ? (
        <a className="shrink-0 rounded-md px-2 py-1 text-xs hover:bg-[var(--muted)]" href="https://github.com/HKUDS/DeepTutor/blob/main/apps/desktop/README.md#optional-manim-renderer" target="_blank" rel="noreferrer">
          {t("Renderer setup instructions")}
        </a>
      ) : null}
    </div>
  );
}
