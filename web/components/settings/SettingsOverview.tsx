"use client";

import { useRef } from "react";
import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { useTranslation } from "react-i18next";
import { APP_LANGUAGES, isAppLanguage, type AppLanguage } from "@/i18n/init";
import AgentSetupHelp from "@/components/settings/AgentSetupHelp";
import {
  SettingRow,
  SettingSection,
  SettingsPageHeader,
  selectClass,
  selectOptionClass,
} from "./shared";
import { RESPONSE_LANGUAGE_OPTIONS, useUiSettings } from "@/features/settings/store";
import { getActiveModel, useSettings } from "@/features/settings/store/SettingsStore";

function LanguageSelect({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (next: AppLanguage) => void;
}) {
  const { t } = useTranslation();
  return (
    <select
      aria-label={label}
      className={`${selectClass} min-w-[200px]`}
      value={value}
      onChange={(event) => {
        const next = event.currentTarget.value;
        if (isAppLanguage(next)) onChange(next);
      }}
    >
      {APP_LANGUAGES.map(({ code, labelKey }) => (
        <option key={code} value={code} className={selectOptionClass}>
          {t(labelKey)}
        </option>
      ))}
    </select>
  );
}

function responseLanguageLabel(code: string): string {
  return (
    RESPONSE_LANGUAGE_OPTIONS.find((option) => option.value === code)?.label ??
    code
  );
}

export default function SettingsOverview() {
  const { t } = useTranslation();
  const {
    language,
    responseLanguage,
    linkedResponseLanguageFrom,
    updateLanguage,
    updateResponseLanguage,
  } = useUiSettings();
  const responseLanguageSelectRef = useRef<HTMLSelectElement>(null);
  const { catalog, catalogEditable } = useSettings();
  // The applied catalog, not the draft: an unapplied model cannot chat yet.
  const chatModel = getActiveModel(catalog, "llm");
  const chatModelName = chatModel?.model
    ? chatModel.name || chatModel.model
    : null;
  return (
    <div>
      <SettingsPageHeader
        title={t("General")}
        description={t(
          "Make DeepTutor feel at home. Apply your preferences using the bar below.",
        )}
      />
      <SettingSection title={t("Language")}>
        <SettingRow
          title={t("Interface language")}
          description={t(
            "Controls navigation, settings, and status text. If the model output language is the same, it changes too.",
          )}
          control={
            <LanguageSelect
              label={t("Interface language")}
              value={language}
              onChange={updateLanguage}
            />
          }
        />
        <SettingRow
          title={t("Model output language")}
          description={t(
            "Sets the default language for chat and capability responses.",
          )}
          control={
            <select
              ref={responseLanguageSelectRef}
              aria-label={t("Model output language")}
              value={responseLanguage}
              onChange={(event) =>
                void updateResponseLanguage(
                  event.target.value as typeof responseLanguage,
                )
              }
              className={`${selectClass} min-w-[200px] pr-8`}
            >
              {RESPONSE_LANGUAGE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          }
        />
        <div
          className={
            linkedResponseLanguageFrom
              ? "flex flex-wrap items-center gap-x-3 gap-y-1 pb-4 text-[13px] leading-relaxed text-[var(--foreground)]"
              : undefined
          }
        >
          {/* Stays mounted so screen readers announce the text when it appears. */}
          <p role="status">
            {linkedResponseLanguageFrom &&
              t(
                "Will also change from {{previous}} to {{next}} when you apply.",
                {
                  previous: responseLanguageLabel(linkedResponseLanguageFrom),
                  next: responseLanguageLabel(responseLanguage),
                },
              )}
          </p>
          {linkedResponseLanguageFrom && (
            <button
              type="button"
              className="underline underline-offset-4 transition-colors hover:text-[var(--muted-foreground)]"
              onClick={() => {
                void updateResponseLanguage(linkedResponseLanguageFrom);
                // This button disappears; leave the keyboard on the setting.
                responseLanguageSelectRef.current?.focus();
              }}
            >
              {t("Keep {{language}}", {
                language: responseLanguageLabel(linkedResponseLanguageFrom),
              })}
            </button>
          )}
        </div>
      </SettingSection>
      {catalogEditable && <SettingSection
        title={chatModelName ? t("Models & services") : t("Set up chat first")}
        description={
          chatModelName
            ? undefined
            : t("Connect a provider and choose a language model. Other services are optional.")
        }
      >
        <AgentSetupHelp />
        {[
          ...(chatModelName
            ? [
                {
                  href: "/settings/llm",
                  title: t("Language models"),
                  description: chatModelName,
                },
              ]
            : []),
          {
            href: "/settings/quick-setup",
            title: t("Quick setup"),
            description: t("Pick a provider, paste your API key, and start chatting in seconds."),
          },
        ].map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className="group flex items-center justify-between gap-5 border-b border-[var(--border)]/50 py-4 last:border-0 rounded-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          >
            <div className="min-w-0">
              <div className="text-[14px] font-medium">{item.title}</div>
              <p className="mt-1 break-words text-[13px] leading-relaxed text-[var(--muted-foreground)]">
                {item.description}
              </p>
            </div>
            <ArrowRight size={17} className="shrink-0 text-[var(--muted-foreground)]" />
          </Link>
        ))}
      </SettingSection>}
      {catalogEditable && <SettingSection
        title={t("Add more when you need it")}
        description={t("These services are not required for basic chat.")}
      >
        {[
          { href: "/settings/embedding", title: t("Knowledge search"), description: t("Configure an embedding model before indexing a knowledge base.") },
          { href: "/settings/search", title: t("Web search"), description: t("Connect a search service to find information on the web.") },
          { href: "/settings/model-config", title: t("settings.modelConfig.title"), description: t("settings.modelConfig.hint") },
        ].map(item => (
          <Link key={item.href} href={item.href} className="flex items-center justify-between gap-5 border-b border-[var(--border)]/50 py-4 last:border-0 rounded-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--ring)]">
            <div>
              <div className="text-[14px] font-medium">{item.title}</div>
              <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">{item.description}</p>
            </div>
            <ArrowRight size={17} className="shrink-0 text-[var(--muted-foreground)]" />
          </Link>
        ))}
      </SettingSection>}
    </div>
  );
}
