"use client";

import { createElement, type ReactNode } from "react";
import { PencilRuler, Shapes } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { CapabilityDef } from "@/features/capabilities/presentation";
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
}

/** What this conversation is creating, if anything. */
export interface TrayCreate {
  value: string | null;
  onChange: (value: CreationKind | null) => void;
}

/**
 * The layer beside the composer (under the box on the empty home composer,
 * above it in a conversation): how this turn works, what it creates, and who
 * answers in what voice. What it draws on — skills, connectors, materials,
 * partners — is picked from the + button or with an @, and shows in the
 * message itself.
 *
 * Picking no mode is plain conversation, so the control names itself until
 * one is chosen and then folds to two marks — its own and the mode's — while
 * the mode also opens the message.
 */
export function ComposerTray({
  controls,
  placement,
  position = "below",
  mode,
  create,
  answer,
  end,
}: {
  /** Lists open toward the page's free space: below on the home screen, above in a conversation. */
  placement: TrayPlacement;
  /** Which side of the composer box the sheet sits on. Defaults to its original place below. */
  position?: "above" | "below";
  controls?: ComposerControls;
  mode?: TrayMode;
  create?: TrayCreate;
  answer?: AnswerModeProps;
  /** A surface's own control for the far end, where who answers sits. */
  end?: ReactNode;
}) {
  return (
    <div className="dt-composer-tray" data-placement={placement} data-position={position}>
      <div className="dt-tray-bar">
        {mode && <ModeMenu {...mode} placement={placement} />}
        {create && controls?.create !== false && <CreateMenu {...create} placement={placement} />}
        {answer && controls?.preferences !== false && <AnswerModeMenu {...answer} placement={placement} />}
        {end}
      </div>
    </div>
  );
}

function ModeMenu({ capabilities, value, onChange, placement }: TrayMode & { placement: TrayPlacement }) {
  const { t } = useTranslation();
  const capabilityLabel = useCapabilityLabel();
  const modes = capabilities.filter((cap) => cap.value !== "" && !cap.legacy);
  const chosen = modes.find((cap) => cap.value === value);
  const ChosenIcon = chosen && modeIcon(chosen);
  const row = (cap: CapabilityDef, close: () => void) => {
    const selected = cap.value === chosen?.value;
    const Icon = modeIcon(cap);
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
        meta={t(cap.description)}
      />
    );
  };
  return (
    <TrayMenu
      icon={<Shapes size={14} strokeWidth={1.7} className="shrink-0" />}
      label={t("Mode")}
      value={chosen ? capabilityLabel(chosen) : undefined}
      valueIcon={ChosenIcon && createElement(ChosenIcon, { size: 15, strokeWidth: 1.7, className: "shrink-0" })}
      active={Boolean(chosen)}
      fold={Boolean(chosen)}
      placement={placement}
    >
      {(close) => (
        <TrayList label={t("Mode")} bare>{modes.map((cap) => row(cap, close))}</TrayList>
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
