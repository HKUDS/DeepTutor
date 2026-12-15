import type { FormulaOffsets } from "./math-verify-offsets";

/**
 * Shared types for post-turn mathematical formula verification.
 */

export type MathVerifyVerdict = "valid" | "invalid" | "undecidable";

export type MathVerifyStatus =
  "pending" | "running" | "done" | "failed" | "skipped";

export interface MathVerifyEvidence {
  method?: string;
  counterexample?: Record<string, string>;
  lhs?: string;
  rhs?: string;
  difference?: string;
}

export interface MathVerifyItem {
  formula_key: string;
  tex: string;
  relation_index: number;
  relation_count?: number;
  verdict: MathVerifyVerdict;
  evidence?: MathVerifyEvidence | null;
  reason?: string | null;
  elapsed_ms?: number;
}

export interface MathVerifySummary {
  valid: number;
  invalid: number;
  undecidable: number;
  unchecked: number;
}

export interface MathVerifyRecord {
  version?: number;
  status: MathVerifyStatus;
  trigger?: "auto" | "manual" | string;
  updated_at?: number;
  summary?: MathVerifySummary;
  items?: MathVerifyItem[];
  error?: string | null;
}

export interface MathVerifyContextValue {
  record: MathVerifyRecord | null;
  showUndecidable?: boolean;
  pollingPaused?: boolean;
  offsets?: FormulaOffsets;
}
