"use client";

import { useState } from "react";
import { Download, Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { downloadBankExport, type BankExportFormat } from "@/lib/practice-api";
import { buildQuestionBankFilter, type QuestionBankController } from "./useQuestionBank";

const formats: Record<BankExportFormat, string> = {
  csv: "CSV",
  xlsx: "Excel (.xlsx)",
  json: "JSON",
  md: "Markdown",
  anki: "Anki (.txt)",
};

export default function BankExport({
  bank,
  mistakesOnly,
}: {
  bank: Pick<
    QuestionBankController,
    "scope" | "reviewFilters" | "searchInput" | "sort" | "selectedIds" | "total" |
    "loading" | "refreshing" | "error"
  >;
  mistakesOnly: boolean;
}) {
  const { t } = useTranslation();
  const [format, setFormat] = useState<BankExportFormat>("csv");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const count = bank.selectedIds.size;
  const disabled = busy || bank.loading || bank.refreshing || !!bank.error || !bank.total;

  async function download() {
    if (disabled) return;
    setBusy(true);
    setError("");
    try {
      const filter = buildQuestionBankFilter(
        bank.scope, bank.reviewFilters, bank.searchInput.trim(), bank.sort,
      );
      await downloadBankExport(format, {
        ...filter,
        mistakes_only: mistakesOnly,
        entry_ids: count ? Array.from(bank.selectedIds) : undefined,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : t("Export failed."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2">
      <div className="inline-flex overflow-hidden rounded-lg border border-border bg-card text-sm">
        <select
          aria-label={t("Export format")}
          value={format}
          disabled={busy}
          onChange={event => setFormat(event.target.value as BankExportFormat)}
          className="border-r border-border bg-background px-2 py-2 focus-visible:outline-offset-[-2px]"
        >
          {Object.entries(formats).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
        <button
          type="button"
          disabled={disabled}
          onClick={() => void download()}
          className="inline-flex items-center gap-1.5 px-3 py-2 font-medium hover:bg-muted focus-visible:outline-offset-[-2px] disabled:opacity-40"
        >
          {busy ? <Loader2 size={15} className="animate-spin" /> : <Download size={15} />}
          {count
            ? t("Export selected ({{count}})", { count })
            : t("Export results ({{count}})", { count: bank.total })}
        </button>
      </div>
      {error && <p role="alert" className="basis-full text-sm text-destructive">{error}</p>}
    </div>
  );
}
