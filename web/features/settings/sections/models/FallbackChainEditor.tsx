"use client";

import { useMemo, useState } from "react";
import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { SettingSection, selectClass } from "@/components/settings/shared";
import { useSettings } from "@/features/settings/store/SettingsStore";

import {
  availableChoices,
  choiceKey,
  fallbackChoices,
  sanitizeChain,
  withoutActive,
  type FallbackEntry,
} from "./fallback-chain";

const MAX_FALLBACKS = 4;

const emptyRow = (): FallbackEntry => ({ profile_id: "", model_id: "" });

/**
 * Edit `services.llm.fallbacks` (#2693): an ordered list of existing
 * profile/model pairs the turn may move to when the active one fails before
 * any output. Edits go to the settings draft, like the default models beside it.
 */
export function FallbackChainEditor() {
  const { t } = useTranslation();
  const { draft: catalog, mutateCatalog, applying } = useSettings();
  const llm = catalog.services.llm;
  const choices = useMemo(() => fallbackChoices(llm.profiles || []), [llm.profiles]);
  const selectable = useMemo(
    () =>
      // The active model is not a fallback of itself: offering it here would
      // let the operator build a chain entry the save silently drops.
      choices.filter(
        (choice) =>
          !(
            choice.profileId === llm.active_profile_id &&
            choice.modelId === llm.active_model_id
          ),
      ),
    [choices, llm.active_model_id, llm.active_profile_id],
  );
  const active = { profile_id: llm.active_profile_id, model_id: llm.active_model_id };
  const stored = withoutActive(llm.fallbacks ?? [], active);

  // The draft holds every chosen model; only a row still being chosen lives here.
  const [adding, setAdding] = useState(false);
  const rows = adding ? [...stored, emptyRow()] : stored;

  const change = (next: FallbackEntry[]) => {
    const chain = withoutActive(sanitizeChain(next, choices, MAX_FALLBACKS), active);
    setAdding(false);
    mutateCatalog((draft) => {
      draft.services.llm.fallbacks = chain;
    });
  };

  const move = (index: number, delta: number) => {
    const next = [...rows];
    [next[index], next[index + delta]] = [next[index + delta], next[index]];
    change(next);
  };

  // A fallback needs a second model to fall back to. An existing chain stays
  // reachable whatever is left of it.
  if (choices.length < 2 && !rows.length) return null;

  const iconButton =
    "grid h-8 w-8 shrink-0 place-items-center rounded-lg text-[var(--muted-foreground)] outline-none hover:bg-[var(--accent)] hover:text-[var(--foreground)] focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:pointer-events-none disabled:opacity-30";

  return (
    <SettingSection
      title={t("settings.modelConfig.fallbacks")}
      description={t(
        "When the active model fails before any output, DeepTutor tries these in order and returns to the primary once its cooldown ends.",
      )}
    >
      <ul className="space-y-2 pt-3 empty:pt-0">
        {rows.map((row, index) => {
          const selected = choices.find(
            (choice) => choice.profileId === row.profile_id && choice.modelId === row.model_id,
          );
          return (
            <li key={`fallback-${index}`} className="flex items-center gap-1">
              <select
                className={`${selectClass} min-w-0 flex-1 py-1.5 text-[13px]`}
                aria-label={t("Fallback {{index}}", { index: index + 1 })}
                disabled={applying}
                value={selected ? choiceKey(row) : ""}
                onChange={(event) => {
                  const picked = choices.find(
                    (choice) =>
                      choiceKey({ profile_id: choice.profileId, model_id: choice.modelId }) ===
                      event.target.value,
                  );
                  if (!picked) return;
                  change(
                    rows.map((item, position) =>
                      position === index
                        ? { profile_id: picked.profileId, model_id: picked.modelId }
                        : item,
                    ),
                  );
                }}
              >
                <option value="" disabled>
                  {t("Choose a configured model")}
                </option>
                {availableChoices(selectable, rows, index).map((choice) => {
                  const key = choiceKey({ profile_id: choice.profileId, model_id: choice.modelId });
                  return (
                    <option key={key} value={key}>
                      {choice.label}
                    </option>
                  );
                })}
              </select>
              <button
                type="button"
                className={iconButton}
                onClick={() => move(index, -1)}
                disabled={applying || index === 0}
                aria-label={t("Move up")}
              >
                <ArrowUp size={15} />
              </button>
              <button
                type="button"
                className={iconButton}
                onClick={() => move(index, 1)}
                disabled={applying || index === rows.length - 1}
                aria-label={t("Move down")}
              >
                <ArrowDown size={15} />
              </button>
              <button
                type="button"
                className={iconButton}
                onClick={() => change(rows.filter((_, position) => position !== index))}
                disabled={applying}
                aria-label={t("Remove fallback")}
              >
                <Trash2 size={15} />
              </button>
            </li>
          );
        })}
      </ul>
      <div className="flex flex-wrap items-center justify-between gap-3 py-3">
        <button
          type="button"
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-[13px] font-medium outline-none hover:bg-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:pointer-events-none disabled:opacity-40"
          onClick={() => setAdding(true)}
          disabled={applying || adding || rows.length >= MAX_FALLBACKS || selectable.length <= rows.length}
        >
          <Plus size={14} />
          {t("Add fallback")}
        </button>
        {rows.length === 0 && (
          <span className="text-[12.5px] text-[var(--muted-foreground)]">
            {t("No fallback configured. The turn fails when the active model fails.")}
          </span>
        )}
      </div>
    </SettingSection>
  );
}
