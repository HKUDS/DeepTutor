"use client";

import { useState } from "react";
import { ChevronRight, KeyRound, Pencil } from "lucide-react";
import { useTranslation } from "react-i18next";

import Modal from "@/components/common/Modal";
import ProviderIcon from "@/components/common/ProviderIcon";
import { useSettings } from "@/features/settings/store/SettingsStore";
import Tooltip from "@/shared/ui/Tooltip";
import { CodeBuddyAuthCard } from "./CodeBuddyAuthCard";
import { CodexOAuthCard } from "./CodexOAuthCard";
import { GitHubCopilotAuthCard } from "./GitHubCopilotAuthCard";

type VendorAccountId = "openai_codex" | "github_copilot" | "codebuddy";

const VENDOR_ACCOUNTS: {
  id: VendorAccountId;
  titleKey: string;
  descKey: string;
}[] = [
  {
    id: "openai_codex",
    titleKey: "modelHub.vendor.codexTitle",
    descKey: "modelHub.vendor.codexDesc",
  },
  {
    id: "github_copilot",
    titleKey: "modelHub.vendor.copilotTitle",
    descKey: "modelHub.vendor.copilotDesc",
  },
  {
    id: "codebuddy",
    titleKey: "modelHub.vendor.codebuddyTitle",
    descKey: "modelHub.vendor.codebuddyDesc",
  },
];

/**
 * Subscription / OAuth vendor accounts section.
 *
 * Uses tonal surface tiles without outer wrapper boxes or hard divider lines:
 * connected accounts appear as sleek single-height tiles; `+ Add account` opens
 * a clean account chooser / authorization dialog so unconnected vendors never
 * bloat the primary canvas.
 */
export function VendorAccountsSection() {
  const { t } = useTranslation();
  const { catalog, reloadSettings } = useSettings();
  const [pickerOpen, setPickerOpen] = useState(false);
  const [activeVendor, setActiveVendor] = useState<VendorAccountId | null>(null);

  const accountStats = (vendorId: VendorAccountId) => {
    const profiles = catalog.services.llm.profiles.filter(
      (p) =>
        p.binding === vendorId ||
        p.provider === vendorId ||
        (vendorId === "openai_codex" && Boolean(p.codex_account_binding)) ||
        p.managed_by === vendorId,
    );
    const modelCount = profiles.reduce((sum, p) => sum + p.models.length, 0);
    return {
      connected: profiles.length > 0 && modelCount > 0,
      modelCount,
    };
  };

  const rowsWithStats = VENDOR_ACCOUNTS.map((vendor) => ({
    ...vendor,
    ...accountStats(vendor.id),
  }));
  const connectedAccounts = rowsWithStats.filter((v) => v.connected);
  const activeMeta = VENDOR_ACCOUNTS.find((v) => v.id === activeVendor);

  const openVendor = (id: VendorAccountId) => {
    setPickerOpen(false);
    setActiveVendor(id);
  };

  return (
    <>
      <section className="space-y-2">
        {/* Section Heading + Pill Action */}
        <div className="flex min-h-7 items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <h2 className="text-[13.5px] font-semibold tracking-tight text-[var(--foreground)]">
              {t("modelHub.vendorAccountsTitle")}
            </h2>
            {connectedAccounts.length > 0 && (
              <span className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] px-1.5 text-[11px] font-medium tabular-nums text-[var(--muted-foreground)]">
                {connectedAccounts.length}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={() => {
              setActiveVendor(null);
              setPickerOpen(true);
            }}
            className="inline-flex h-7 items-center gap-1.5 rounded-full bg-[color-mix(in_srgb,var(--muted)_55%,var(--background))] px-3 text-[12px] font-medium text-[var(--foreground)] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_8%,transparent)] transition-colors hover:bg-[color-mix(in_srgb,var(--muted)_80%,var(--background))]"
          >
            <KeyRound size={12.5} strokeWidth={1.6} />
            <span>{t("modelHub.addAccountButton")}</span>
          </button>
        </div>

        {/* Connected Account Tiles (6px gap, zero hard 1px borders) */}
        {connectedAccounts.length > 0 ? (
          <ul className="space-y-1.5">
            {connectedAccounts.map((vendor) => (
              <li
                key={vendor.id}
                className="flex items-center justify-between gap-3 rounded-xl bg-[color-mix(in_srgb,var(--muted)_34%,var(--background))] px-4 py-3 ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_4.5%,transparent)] transition-colors hover:bg-[color-mix(in_srgb,var(--muted)_50%,var(--background))]"
              >
                <div className="flex min-w-0 flex-1 items-center gap-3">
                  <div className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-[var(--background)] shadow-[0_1px_2px_rgba(0,0,0,0.05)] ring-1 ring-[color-mix(in_srgb,var(--foreground)_6%,transparent)]">
                    <ProviderIcon provider={vendor.id} size={15} />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="truncate text-[13.5px] font-medium text-[var(--foreground)]">
                        {t(vendor.titleKey)}
                      </span>
                      <span className="rounded bg-[color-mix(in_srgb,var(--foreground)_6%,transparent)] px-1.5 py-0.5 text-[11px] text-[var(--muted-foreground)]">
                        {t("modelHub.subscriptionBadge")}
                      </span>
                      <span className="rounded bg-emerald-500/12 px-1.5 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-400">
                        {t("modelHub.connectedWithModels", {
                          count: vendor.modelCount,
                        })}
                      </span>
                    </div>
                  </div>
                </div>

                <Tooltip label={t("modelHub.manageAccount")} side="top">
                  <button
                    type="button"
                    aria-label={`${t("modelHub.manageAccount")} · ${t(vendor.titleKey)}`}
                    onClick={() => openVendor(vendor.id)}
                    className="inline-flex size-7 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] hover:text-[var(--foreground)]"
                  >
                    <Pencil size={14} strokeWidth={1.5} />
                  </button>
                </Tooltip>
              </li>
            ))}
          </ul>
        ) : (
          <div className="flex items-center justify-between gap-3 rounded-xl bg-[color-mix(in_srgb,var(--muted)_26%,var(--background))] px-4 py-3 text-[12.5px] text-[var(--muted-foreground)] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_4%,transparent)]">
            <span className="min-w-0 truncate">
              {t("modelHub.noVendorAccountsHint")}
            </span>
          </div>
        )}
      </section>

      {/* Account Chooser Modal */}
      <Modal
        isOpen={pickerOpen}
        onClose={() => setPickerOpen(false)}
        title={t("modelHub.vendorAccountsTitle")}
        width="md"
      >
        <div className="space-y-1.5 p-4">
          <p className="mb-2.5 px-1 text-[12.5px] text-[var(--muted-foreground)]">
            {t("modelHub.vendorAccountsDesc")}
          </p>
          {rowsWithStats.map((vendor) => (
            <button
              key={vendor.id}
              type="button"
              onClick={() => openVendor(vendor.id)}
              className="flex w-full items-center justify-between gap-3 rounded-xl bg-[color-mix(in_srgb,var(--muted)_34%,var(--background))] px-3.5 py-3 text-left ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_4.5%,transparent)] transition-colors hover:bg-[color-mix(in_srgb,var(--muted)_55%,var(--background))]"
            >
              <span className="flex min-w-0 flex-1 items-center gap-3">
                <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-[var(--background)] shadow-[0_1px_2px_rgba(0,0,0,0.05)] ring-1 ring-[color-mix(in_srgb,var(--foreground)_6%,transparent)]">
                  <ProviderIcon provider={vendor.id} size={16} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="truncate text-[13.5px] font-medium text-[var(--foreground)]">
                      {t(vendor.titleKey)}
                    </span>
                    {vendor.connected && (
                      <span className="rounded bg-emerald-500/12 px-1.5 py-0.5 text-[10.5px] font-medium text-emerald-700 dark:text-emerald-400">
                        {t("modelHub.testReachable")}
                      </span>
                    )}
                  </span>
                  <span className="mt-0.5 block truncate text-[12px] text-[var(--muted-foreground)]">
                    {t(vendor.descKey)}
                  </span>
                </span>
              </span>
              <ChevronRight
                size={15}
                strokeWidth={1.5}
                className="shrink-0 text-[var(--muted-foreground)]"
              />
            </button>
          ))}
        </div>
      </Modal>

      {/* Selected Vendor OAuth Detail Modal */}
      <Modal
        isOpen={activeVendor !== null}
        onClose={() => setActiveVendor(null)}
        title={activeMeta ? t(activeMeta.titleKey) : t("modelHub.vendorAccountsTitle")}
        titleIcon={
          activeMeta ? <ProviderIcon provider={activeMeta.id} size={17} /> : undefined
        }
        width="lg"
      >
        <div className="max-h-[75dvh] overflow-y-auto p-5">
          {activeVendor === "openai_codex" && <CodexOAuthCard />}
          {activeVendor === "github_copilot" && (
            <GitHubCopilotAuthCard onAuthenticated={() => void reloadSettings()} />
          )}
          {activeVendor === "codebuddy" && <CodeBuddyAuthCard />}
        </div>
      </Modal>
    </>
  );
}
