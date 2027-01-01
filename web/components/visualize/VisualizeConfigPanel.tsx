"use client";

import {
  memo,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import Tooltip from "@/shared/ui/Tooltip";
import {
  summarizeVisualizeConfig,
  type VisualizeFormConfig,
} from "@/lib/visualize-types";
import {
  importVisualizer,
  installBundledVisualizer,
  listVisualizers,
  setVisualizerEnabled,
  uninstallVisualizer,
  type VisualizerCatalogItem,
} from "@/lib/visualizers-api";
import {
  CollapsibleConfigSection,
  Field,
  INPUT_CLS,
} from "@/components/chat/home/composer-field";

interface VisualizeConfigPanelProps {
  value: VisualizeFormConfig;
  onChange: (next: VisualizeFormConfig) => void;
  /**
   * When provided, the panel is wrapped in a `CollapsibleConfigSection`.
   * Omit both to render bare for the chat Activity panel.
   */
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
}

// Offered until the catalog answers, or when it cannot be read.
const BUILTIN_TYPES = [
  { id: "chartjs", display_name: "Chart.js" },
  { id: "svg", display_name: "SVG" },
  { id: "mermaid", display_name: "Mermaid" },
  { id: "mindmap", display_name: "Mind map" },
  { id: "html", display_name: "HTML" },
  { id: "manim_video", display_name: "Animation" },
  { id: "manim_image", display_name: "Storyboard" },
];

export default memo(function VisualizeConfigPanel({
  value,
  onChange,
  collapsed,
  onToggleCollapsed,
}: VisualizeConfigPanelProps) {
  const { t } = useTranslation();
  const [catalog, setCatalog] = useState<VisualizerCatalogItem[]>([]);
  const [catalogStatus, setCatalogStatus] = useState<
    "loading" | "ready" | "failed"
  >("loading");
  const [catalogError, setCatalogError] = useState("");
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState("");
  const typesLabelId = useId();
  const importRef = useRef<HTMLInputElement>(null);
  const update = <K extends keyof VisualizeFormConfig>(
    key: K,
    val: VisualizeFormConfig[K],
  ) => onChange({ ...value, [key]: val });

  // Manim modes need extra knobs (render quality, style hint) — match what
  // the legacy Animator panel exposed so users don't lose granularity when
  // they pick "Animation" / "Storyboard" here.
  const isManim =
    value.render_mode === "manim_video" || value.render_mode === "manim_image";

  const refreshCatalog = useCallback(async () => {
    try {
      setCatalog(await listVisualizers());
      setCatalogError("");
      setCatalogStatus("ready");
    } catch (error) {
      setCatalogStatus("failed");
      setCatalogError(error instanceof Error ? error.message : String(error));
    }
  }, []);

  useEffect(() => {
    void refreshCatalog();
  }, [refreshCatalog]);

  const enabledTypes = useMemo(
    () => catalog.filter((item) => item.installed && item.enabled),
    [catalog],
  );
  const installableTypes = useMemo(
    () =>
      catalog.filter((item) => item.origin === "bundled" && !item.installed),
    [catalog],
  );
  const disabledTypes = useMemo(
    () => catalog.filter((item) => item.installed && !item.enabled),
    [catalog],
  );
  const catalogKnown = catalogStatus === "ready" || catalog.length > 0;
  const renderOptions = catalogKnown ? enabledTypes : BUILTIN_TYPES;
  const selected = catalog.find((item) => item.id === value.render_mode);

  const retryCatalog = () => {
    setCatalogStatus("loading");
    void refreshCatalog();
  };

  const mutate = async (key: string, action: () => Promise<void>) => {
    setBusy(key);
    setActionError("");
    try {
      await action();
      await refreshCatalog();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy("");
    }
  };

  const body = (
    <>
      <Field label={t("Render Mode")} width="w-[140px]">
        <select
          value={value.render_mode}
          onChange={(e) =>
            update(
              "render_mode",
              e.target.value as VisualizeFormConfig["render_mode"],
            )
          }
          className={`${INPUT_CLS} w-full`}
        >
          <option value="auto">{t("Auto")}</option>
          {renderOptions.map((item) => (
            <option key={item.id} value={item.id}>
              {t(item.display_name)}
            </option>
          ))}
          {value.render_mode !== "auto" &&
          !renderOptions.some((item) => item.id === value.render_mode) ? (
            <option value={value.render_mode} disabled>
              {catalogKnown
                ? `${value.render_mode} (${t("Unavailable")})`
                : summarizeVisualizeConfig(value, t)}
            </option>
          ) : null}
        </select>
      </Field>

      {isManim ? (
        <>
          <Field label={t("Quality")} width="w-[100px]">
            <select
              value={value.quality}
              onChange={(e) =>
                update(
                  "quality",
                  e.target.value as VisualizeFormConfig["quality"],
                )
              }
              className={`${INPUT_CLS} w-full`}
            >
              <option value="low">{t("Low")}</option>
              <option value="medium">{t("Medium")}</option>
              <option value="high">{t("High")}</option>
            </select>
          </Field>

          <Field label={t("Style Hint")} width="min-w-[160px] flex-1">
            <input
              type="text"
              value={value.style_hint}
              onChange={(e) => update("style_hint", e.target.value)}
              placeholder={t("Style, pacing, color...")}
              className={`${INPUT_CLS} w-full`}
            />
          </Field>
        </>
      ) : null}

      {/* A group, not a <label>: clicking a label presses the first button
          inside it, which here would install or import something. */}
      <div
        role="group"
        aria-labelledby={typesLabelId}
        className="flex min-w-[210px] flex-1 flex-col"
      >
        <span
          id={typesLabelId}
          className="mb-0.5 text-[10px] font-medium text-[var(--muted-foreground)]"
        >
          {t("Visualizer Types")}
        </span>
        <p
          role="status"
          className="text-[11px] text-[var(--muted-foreground)] empty:hidden"
        >
          {catalogStatus === "loading"
            ? t("Loading...")
            : catalogStatus === "failed"
              ? null
              : catalog.length === 0
                ? t("No visualizer types were found.")
                : enabledTypes.length === 0
                  ? t("No visualizer types are enabled.")
                  : t("Enabled: {{names}}", {
                      names: enabledTypes
                        .map((item) => t(item.display_name))
                        .join(", "),
                    })}
        </p>
        {catalogStatus === "failed" ? (
          <div
            role="alert"
            className="text-[11px] text-[var(--destructive)]"
          >
            {t("Visualizer types could not be loaded.")} {catalogError}{" "}
            <button
              type="button"
              onClick={retryCatalog}
              className="font-semibold underline"
            >
              {t("Retry")}
            </button>
          </div>
        ) : null}
        <div className="flex min-h-8 flex-wrap items-center gap-1.5">
          {installableTypes.map((item) => (
            <Tooltip key={item.id} label={t(item.display_name)} description={item.description}>
              <button
                type="button"
                disabled={Boolean(busy)}
                onClick={() =>
                  void mutate(`install:${item.id}`, () =>
                    installBundledVisualizer(item.id),
                  )
                }
                className="rounded-md border border-[var(--border)] px-2 py-1 text-[10px] text-[var(--muted-foreground)] hover:text-[var(--foreground)] disabled:opacity-50"
              >
                + {t(item.display_name)}
              </button>
            </Tooltip>
          ))}
          {disabledTypes.map((item) => (
            <button
              key={item.id}
              type="button"
              disabled={Boolean(busy)}
              onClick={() =>
                void mutate(`enable:${item.id}`, () =>
                  setVisualizerEnabled(item.id, true),
                )
              }
              className="rounded-md border border-[var(--border)] px-2 py-1 text-[10px] text-[var(--muted-foreground)] hover:text-[var(--foreground)] disabled:opacity-50"
            >
              {t("Enable")} {t(item.display_name)}
            </button>
          ))}
          <button
            type="button"
            disabled={Boolean(busy)}
            onClick={() => importRef.current?.click()}
            className="rounded-md border border-dashed border-[var(--border)] px-2 py-1 text-[10px] text-[var(--muted-foreground)] hover:text-[var(--foreground)] disabled:opacity-50"
          >
            {t("Import .zip")}
          </button>
          <input
            ref={importRef}
            type="file"
            accept=".zip,application/zip"
            className="hidden"
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) {
                void mutate("import", () => importVisualizer(file));
              }
            }}
          />
          {selected?.installed ? (
            <button
              type="button"
              disabled={Boolean(busy)}
              onClick={() => {
                update("render_mode", "auto");
                void mutate(`disable:${selected.id}`, () =>
                  setVisualizerEnabled(selected.id, false),
                );
              }}
              className="rounded-md border border-[var(--border)] px-2 py-1 text-[10px] text-[var(--muted-foreground)] hover:text-[var(--foreground)] disabled:opacity-50"
            >
              {t("Disable selected")}
            </button>
          ) : null}
          {selected?.installed && selected.uninstallable ? (
            <button
              type="button"
              disabled={Boolean(busy)}
              onClick={() => {
                update("render_mode", "auto");
                void mutate(`remove:${selected.id}`, () =>
                  uninstallVisualizer(selected.id),
                );
              }}
              className="rounded-md border border-red-300/60 px-2 py-1 text-[10px] text-red-500 disabled:opacity-50"
            >
              {t("Uninstall selected")}
            </button>
          ) : null}
          {busy ? (
            <span className="text-[10px] text-[var(--muted-foreground)]">
              {t("Updating...")}
            </span>
          ) : null}
        </div>
        {actionError ? (
          <p role="alert" className="mt-1 text-[11px] text-[var(--destructive)]">
            {actionError}
          </p>
        ) : null}
      </div>
    </>
  );

  if (collapsed === undefined) {
    return (
      <div className="flex flex-wrap items-end gap-x-3 gap-y-2 px-3.5 py-2.5">
        {body}
      </div>
    );
  }

  return (
    <CollapsibleConfigSection
      collapsed={collapsed}
      summary={summarizeVisualizeConfig(value, t)}
      onToggleCollapsed={onToggleCollapsed ?? (() => undefined)}
      bodyClassName="flex flex-wrap items-end gap-x-3 gap-y-2 px-3.5 pb-2.5"
    >
      {body}
    </CollapsibleConfigSection>
  );
});
