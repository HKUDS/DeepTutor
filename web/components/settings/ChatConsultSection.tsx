"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSettings } from "@/features/settings/store/SettingsStore";
import { applyExtensionPayload } from "@/lib/settings-extensions";
import { getChatConsult, unavailableConsult, type ConsultOptions, type ConsultSettings } from "@/lib/chat-consult";
import { SettingRow, SettingSection, nativeSelectClass } from "./shared";

export default function ChatConsultSection() {
  const { t } = useTranslation();
  const { registerExtension, pendingExtensionPayload, draftRevision } = useSettings();
  const [options, setOptions] = useState<ConsultOptions | null>(null);
  const [draft, setDraft] = useState<ConsultSettings | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void getChatConsult().then((data) => {
      if (cancelled) return;
      setOptions(data);
      setDraft((pendingExtensionPayload("chat-consult") as ConsultSettings | undefined) ?? data.settings);
      setFailed(false);
    }).catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [pendingExtensionPayload, draftRevision]);

  const save = useCallback(async () => {
    if (!draft) return;
    await applyExtensionPayload("chat-consult", draft);
    setOptions((old) => old && { ...old, settings: draft });
  }, [draft]);

  const dirty = !!draft && JSON.stringify(options?.settings) !== JSON.stringify(draft);
  useEffect(() => {
    registerExtension("chat-consult", { dirty, save, payload: draft });
    return () => registerExtension("chat-consult", null);
  }, [registerExtension, dirty, save, draft]);

  if (failed) return <p role="alert">{t("Failed to load settings")}</p>;
  if (!options || !draft) return null;
  const [min, max] = options.bounds;
  const target = draft.consult_partner_id ? `partner:${draft.consult_partner_id}` : draft.knowledge_bases[0] ?? "";
  return (
    <SettingSection title={t("consult.newChats")} description={t("consult.hint")}>
      <SettingRow title={t("consult.target")} control={
        <select aria-label={t("consult.target")} className={nativeSelectClass} value={target}
          onChange={({ target: { value } }) => setDraft({
            ...draft,
            knowledge_bases: value.startsWith("account:kb:") ? [value] : [],
            consult_partner_id: value.startsWith("partner:") ? value.slice(8) : null,
          })}>
          <option value="">{t("None")}</option>
          {unavailableConsult(options, draft) && <option value={target} disabled>{t("Unavailable")}</option>}
          <optgroup label={t("Ask subagent")}>
            {Object.entries(options.agents).map(([ref, name]) => <option key={ref} value={ref}>{name}</option>)}
          </optgroup>
          <optgroup label={t("Ask partner")}>
            {Object.entries(options.partners).map(([id, name]) => <option key={id} value={`partner:${id}`}>{name}</option>)}
          </optgroup>
        </select>
      } />
      <SettingRow title={t("Max rounds DeepTutor may ask")} control={
        <select aria-label={t("Max rounds DeepTutor may ask")} className={nativeSelectClass}
          value={draft.subagent_consult_budget ?? ""}
          onChange={({ target: { value } }) => setDraft({ ...draft, subagent_consult_budget: value ? Number(value) : null })}>
          <option value="">{t("System default")} ({options.system_budget})</option>
          {Array.from({ length: max - min + 1 }, (_, i) => <option key={i} value={i + min}>{i + min}</option>)}
        </select>
      } />
    </SettingSection>
  );
}
