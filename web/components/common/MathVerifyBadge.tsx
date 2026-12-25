"use client";

import React, { createContext, useContext, useMemo } from "react";
import { Check, HelpCircle, Loader2, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Tooltip } from "@/shared/ui/Tooltip";
import type {
  MathVerifyContextValue,
  MathVerifyItem,
  MathVerifyVerdict,
} from "@/lib/math-verify-types";

const MathVerifyContext = createContext<MathVerifyContextValue | null>(null);

export function MathVerifyProvider({
  value,
  children,
}: {
  value: MathVerifyContextValue | null;
  children: React.ReactNode;
}) {
  return (
    <MathVerifyContext.Provider value={value}>
      {children}
    </MathVerifyContext.Provider>
  );
}

export function useMathVerifyContext(): MathVerifyContextValue | null {
  return useContext(MathVerifyContext);
}

function formatCounterexample(
  item: MathVerifyItem,
  t: (key: string, opts?: Record<string, unknown>) => string,
): string {
  const ev = item.evidence;
  if (!ev) return t("mathVerify.invalidDesc");
  const ce = ev.counterexample ?? {};
  const bindings = Object.entries(ce)
    .map(([k, v]) => `${k} = ${v}`)
    .join(", ");
  const comparison =
    ev.lhs !== undefined && ev.rhs !== undefined
      ? t("mathVerify.sidesComparison", { lhs: ev.lhs, rhs: ev.rhs })
      : "";
  const sides = ev.difference
    ? comparison + " (Δ = " + ev.difference + ")"
    : comparison;
  if (bindings && sides) {
    return t("mathVerify.counterexampleWithBindings", { bindings, sides });
  }
  if (sides) return sides;
  if (bindings) return `${t("mathVerify.counterexamplePrefix")}: ${bindings}`;
  return t("mathVerify.invalidDesc");
}

function formatUndecidableReason(
  reason: string | null | undefined,
  t: (key: string) => string,
): string {
  switch (reason) {
    case "missing_assumptions":
      return t("mathVerify.reason.missingAssumptions");
    case "unsupported_construct":
      return t("mathVerify.reason.unsupportedConstruct");
    case "rounded_value":
      return t("mathVerify.reason.roundedValue");
    case "free_text":
      return t("mathVerify.reason.freeText");
    case "timeout":
      return t("mathVerify.reason.timeout");
    case "no_proof_no_counterexample":
      return t("mathVerify.reason.noProof");
    case "parse_failed":
    default:
      return t("mathVerify.reason.parseFailed");
  }
}

function aggregateItems(items: MathVerifyItem[]): {
  verdict: MathVerifyVerdict;
  primaryItem: MathVerifyItem;
} {
  const sorted = [...items].sort(
    (a, b) => (a.relation_index ?? 0) - (b.relation_index ?? 0),
  );
  const invalid = sorted.find((item) => item.verdict === "invalid");
  if (invalid) {
    return { verdict: "invalid", primaryItem: invalid };
  }
  if (sorted.every((item) => item.verdict === "valid")) {
    return { verdict: "valid", primaryItem: sorted[0] };
  }
  const undec =
    sorted.find((item) => item.verdict === "undecidable") ?? sorted[0];
  return { verdict: "undecidable", primaryItem: undec };
}

export function MathVerifyFormulaWrapper({
  mvKey,
  occurrence,
  displayMode,
  isRelationalCandidate,
  contextValue,
  children,
}: {
  mvKey: string;
  occurrence: number;
  displayMode: boolean;
  isRelationalCandidate: boolean;
  contextValue: MathVerifyContextValue;
  children: React.ReactNode;
}) {
  const { t } = useTranslation();
  const { record, showUndecidable = false } = contextValue;
  const items = record?.items;
  // Auto-formatted math (e.g. code examples) must not borrow the next block's result.
  const position = contextValue.offsets
    ? contextValue.offsets.get(mvKey)?.[occurrence]
    : occurrence;

  const matchedItems = useMemo(() => {
    if (!items?.length || position === undefined) return [];
    // Persisted items are in document order. Each new span restarts its
    // relation indices at zero, including records saved before this change.
    let current = -1;
    return items.filter((item) => {
      if (item.formula_key !== mvKey) return false;
      if (item.relation_index === 0) current++;
      return current === position;
    });
  }, [mvKey, position, items]);

  const isRunning =
    !contextValue.pollingPaused &&
    (record?.status === "pending" || record?.status === "running");

  // A valid prefix is not proof of a whole chain. A counterexample is
  // conclusive even when later relations were outside the job budget.
  const incomplete =
    matchedItems.length < (matchedItems[0]?.relation_count ?? 0) &&
    !matchedItems.some((item) => item.verdict === "invalid");
  // Nothing to annotate for plain variables / definitions
  if (
    (incomplete || matchedItems.length === 0) &&
    !(isRunning && isRelationalCandidate)
  ) {
    return displayMode ? <div>{children}</div> : <span>{children}</span>;
  }

  let badgeNode: React.ReactNode = null;

  if ((incomplete || matchedItems.length === 0) && isRunning) {
    badgeNode = (
      <Tooltip
        label={t("mathVerify.verifying")}
        side="top"
        as="span"
        className="inline-flex align-middle"
      >
        <span
          data-mv-badge="pending"
          aria-label={t("mathVerify.verifying")}
          className="ml-1 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-[var(--muted)] text-[var(--muted-foreground)]"
        >
          <Loader2 className="h-2.5 w-2.5 animate-spin" aria-hidden="true" />
        </span>
      </Tooltip>
    );
  } else if (matchedItems.length > 0) {
    const { verdict, primaryItem } = aggregateItems(matchedItems);
    if (verdict === "valid") {
      const stepNote =
        matchedItems.length > 1
          ? t("mathVerify.validStepsDesc", { count: matchedItems.length })
          : t("mathVerify.validDesc");
      badgeNode = (
        <Tooltip
          label={t("mathVerify.verdict.valid")}
          description={stepNote}
          side="top"
          as="span"
          className="inline-flex align-middle"
        >
          <span
            tabIndex={0}
            data-mv-badge="valid"
            aria-label={t("mathVerify.verdict.valid")}
            className="ml-1 inline-flex h-4 w-4 shrink-0 cursor-help items-center justify-center rounded-full bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
          >
            <Check className="h-2.5 w-2.5 stroke-[2.5]" aria-hidden="true" />
          </span>
        </Tooltip>
      );
    } else if (verdict === "invalid") {
      const desc = formatCounterexample(primaryItem, t);
      badgeNode = (
        <Tooltip
          label={t("mathVerify.verdict.invalid")}
          description={desc}
          side="top"
          as="span"
          className="inline-flex align-middle"
        >
          <span
            tabIndex={0}
            data-mv-badge="invalid"
            aria-label={`${t("mathVerify.verdict.invalid")}: ${desc}`}
            className="ml-1 inline-flex h-4 w-4 shrink-0 cursor-help items-center justify-center rounded-full bg-[var(--destructive)]/15 text-[var(--destructive)]"
          >
            <X className="h-2.5 w-2.5 stroke-[2.5]" aria-hidden="true" />
          </span>
        </Tooltip>
      );
    } else if (showUndecidable) {
      const desc = formatUndecidableReason(primaryItem.reason, t);
      badgeNode = (
        <Tooltip
          label={t("mathVerify.verdict.undecidable")}
          description={desc}
          side="top"
          as="span"
          className="inline-flex align-middle"
        >
          <span
            tabIndex={0}
            data-mv-badge="undecidable"
            aria-label={`${t("mathVerify.verdict.undecidable")}: ${desc}`}
            className="ml-1 inline-flex h-4 w-4 shrink-0 cursor-help items-center justify-center rounded-full bg-[var(--muted)] text-[var(--muted-foreground)]"
          >
            <HelpCircle
              className="h-2.5 w-2.5 stroke-[2.2]"
              aria-hidden="true"
            />
          </span>
        </Tooltip>
      );
    }
  }

  if (!badgeNode) {
    return displayMode ? <div>{children}</div> : <span>{children}</span>;
  }

  if (displayMode) {
    return (
      <div
        data-mv-wrapper={mvKey}
        className="group/mv relative my-1 flex items-center justify-between gap-2"
      >
        <div className="min-w-0 flex-1 overflow-x-auto">{children}</div>
        <div className="shrink-0 self-center">{badgeNode}</div>
      </div>
    );
  }

  return (
    <span data-mv-wrapper={mvKey} className="inline-flex items-baseline">
      <span>{children}</span>
      {badgeNode}
    </span>
  );
}
