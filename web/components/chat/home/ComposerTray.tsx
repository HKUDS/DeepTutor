"use client";

import { createElement, type ReactNode } from "react";
import { MessageSquare, PencilRuler, Shapes, Sparkles } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  ROUTING_MODE_ORDER,
  supportsBackgroundCapability,
  type CapabilityDef,
} from "@/features/capabilities/presentation";
import { useCapabilityLabel } from "@/features/ui-layout/tokens";
import { TrayList, TrayMenu, TrayOption, type TrayPlacement } from "./ComposerTrayMenu";
import AnswerModeMenu, { type AnswerModeProps } from "./AnswerModeMenu";
import { modeIcon } from "./ComposerIcons";
import { CREATE_KINDS, CREATE_MENU, isCreationKind, type CreationKind } from "@/lib/creations";
import type { ComposerControls } from "@/lib/page-customization";

/** The turn's mode; `""` is a plain conversation, which is no mode at all. */
export interface TrayMode {
  capabilities: CapabilityDef[];
  value: string;
  onChange: (value: string) => void;
  autoRouteEnabled?: boolean;
  onAutoRouteChange?: (enabled: boolean) => void;
}

/** What this conversation is creating, if anything. */
export interface TrayCreate {
  value: string | null;
  onChange: (value: CreationKind | null) => void;
}

/**
 * The layer under the composer: how this turn works, what it
 * creates, and who answers in what
 * voice. What it draws on — skills, connectors, materials, partners — is
 * picked from the + button or with an @, and shows in the message itself.
 *
 * Picking no mode is plain conversation, so the control names itself until
 * one is chosen and then folds to two marks — its own and the mode's — while
 * the mode also opens the message.
 */
export function ComposerTray({
  controls,
  placement,
  mode,
  create,
  answer,
  end,
}: {
  /** Lists open toward the page's free space: below on the home screen, above in a conversation. */
  placement: TrayPlacement;
  controls?: ComposerControls;
  mode?: TrayMode;
  create?: TrayCreate;
  answer?: AnswerModeProps;
  /** A surface's own control for the far end, where who answers sits. */
  end?: ReactNode;
}) {
  return (
    <div className="dt-composer-tray" data-placement={placement}>
      <div className="dt-tray-bar">
        {mode && <ModeMenu {...mode} placement={placement} />}
        {create && controls?.create !== false && <CreateMenu {...create} placement={placement} />}
        {answer && controls?.preferences !== false && <AnswerModeMenu {...answer} placement={placement} />}
        {end}
      </div>
    </div>
  );
}

function ModeMenu({
  capabilities,
  value,
  onChange,
  autoRouteEnabled = false,
  onAutoRouteChange,
  placement,
}: TrayMode & { placement: TrayPlacement }) {
  const { t } = useTranslation();
  const capabilityLabel = useCapabilityLabel();
  const modes = capabilities.filter((cap) => cap.value !== "" && !cap.legacy);
  const chosen = modes.find((cap) => cap.value === value);
  const ChosenIcon = chosen && modeIcon(chosen);
  const merged = Boolean(onAutoRouteChange);
  const displayValue = chosen
    ? capabilityLabel(chosen)
    : merged
      ? autoRouteEnabled
        ? t("Auto")
        : t("Chat-only")
      : undefined;
  const row = (cap: CapabilityDef, close: () => void) => {
    const selected = cap.value === chosen?.value;
    const Icon = modeIcon(cap);
    const supportsBg = merged && supportsBackgroundCapability(cap.value);
    const meta = supportsBg
      ? `${t(cap.description)} · ${t("Supports background")}`
      : t(cap.description);
    return (
      <TrayOption
        key={cap.value}
        selected={selected}
        // The chosen mode again is the way back to plain conversation.
        onSelect={() => {
          onChange(selected ? "" : cap.value);
          close();
        }}
        leading={<Icon size={22} strokeWidth={1.5} />}
        title={capabilityLabel(cap)}
        meta={meta}
      />
    );
  };
  return (
    <TrayMenu
      icon={<Shapes size={14} strokeWidth={1.7} className="shrink-0" />}
      label={t("Mode")}
      value={displayValue}
      valueIcon={ChosenIcon && createElement(ChosenIcon, { size: 15, strokeWidth: 1.7, className: "shrink-0" })}
      active={Boolean(chosen) || merged}
      fold={Boolean(chosen)}
      placement={placement}
    >
      {(close) => (
        <TrayList label={t("Mode")} bare>
          {merged ? (
            <>
              <TrayOption
                selected={!chosen && autoRouteEnabled}
                onSelect={() => {
                  onChange("");
                  onAutoRouteChange?.(true);
                  close();
                }}
                leading={<Sparkles size={22} strokeWidth={1.5} />}
                title={t("Auto (smart routing)")}
                meta={t("Switches automatically when needed. The conversation stays Chat.")}
              />
              <div className="mx-1 my-1.5 border-t border-[color-mix(in_srgb,var(--border)_65%,transparent)]" />
              <div className="px-2.5 pb-1 text-[11px] text-[var(--muted-foreground)]">
                {t("Manual fixed modes")}
              </div>
              <TrayOption
                selected={!chosen && !autoRouteEnabled}
                onSelect={() => {
                  onChange("");
                  onAutoRouteChange?.(false);
                  close();
                }}
                leading={<MessageSquare size={22} strokeWidth={1.5} />}
                title={t("Chat-only")}
                meta={t("Locks this conversation to Chat.")}
              />
            </>
          ) : null}
          {[...modes]
            .sort(
              (a, b) =>
                (ROUTING_MODE_ORDER[a.value] ?? 99) -
                (ROUTING_MODE_ORDER[b.value] ?? 99),
            )
            .map((cap) => row(cap, close))}
        </TrayList>
      )}
    </TrayMenu>
  );
}

function CreateMenu({ value, onChange, placement }: TrayCreate & { placement: TrayPlacement }) {
  const { t } = useTranslation();
  const chosen = isCreationKind(value) ? CREATE_KINDS[value] : null;
  return (
    <TrayMenu
      icon={<PencilRuler size={14} strokeWidth={1.7} className="shrink-0" />}
      label={t("Create")}
      value={chosen ? t(chosen.labelKey) : undefined}
      valueIcon={chosen && createElement(chosen.icon, { size: 15, strokeWidth: 1.7, className: "shrink-0" })}
      active={Boolean(chosen)}
      fold={Boolean(chosen)}
      placement={placement}
    >
      {(close) => (
        <TrayList label={t("Create")} bare>
          {CREATE_MENU.map((kind) => {
            const { icon: Icon, labelKey, hintKey = "" } = CREATE_KINDS[kind];
            const selected = kind === chosen?.kind;
            return (
              <TrayOption
                key={kind}
                selected={selected}
                // The chosen kind again is the way back to plain conversation.
                onSelect={() => {
                  onChange(selected ? null : kind);
                  close();
                }}
                leading={<Icon size={22} strokeWidth={1.5} />}
                title={t(labelKey)}
                meta={t(hintKey)}
              />
            );
          })}
        </TrayList>
      )}
    </TrayMenu>
  );
}
