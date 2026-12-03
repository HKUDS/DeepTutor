"use client";

/**
 * A learner's persona is locked server-side (`learning_access.apply_learning_policy`
 * always sends `teacher`). The composer's Preferences menu still offered
 * "默认" on a new chat and failed to load partners, which suggested a choice
 * that does not exist. Learners see the fixed persona instead.
 */

import { useEffect, useState } from "react";
import { UserRound } from "lucide-react";
import { useTranslation } from "react-i18next";
import { fetchAuthStatus } from "@/lib/auth";

/** The only persona a learning account can use (`LEARNING_PERSONAS`). */
export const LEARNER_PERSONA = "teacher";

/**
 * True on a learning account. Unlike `useAuthStatus` it changes state only
 * when the account *is* a learner, so the composer every other account (and
 * every upstream test) renders never re-renders because of it.
 */
export function useIsLearner(): boolean {
  const [learner, setLearner] = useState(false);
  useEffect(() => {
    let alive = true;
    fetchAuthStatus()
      .then((status) => {
        if (alive && status?.learning_policy) setLearner(true);
      })
      .catch(() => undefined); // unknown means "not a learner": upstream behaviour
    return () => {
      alive = false;
    };
  }, []);
  return learner;
}

/** The persona and partner menus do not apply to a learner. */
export const useLockedPersona = useIsLearner;

/** Same look as the tray's menu buttons, without the menu. */
export function LockedPersonaChip() {
  const { t } = useTranslation();
  return (
    <span className="dt-tray-menu is-end" data-testid="coco-locked-persona">
      <span className="dt-tray-button" aria-disabled="true" style={{ cursor: "default" }}>
        <UserRound size={14} strokeWidth={1.7} className="shrink-0" />
        <span className="dt-tray-label">{t("Preferences")}</span>
        <span className="dt-tray-value">{LEARNER_PERSONA}</span>
      </span>
    </span>
  );
}
