import type { KbIndexingOverrides } from "@/features/knowledge/model/types";

export const PARSE_ENGINE_OPTIONS = [
  "text_only",
  "mineru",
  "docling",
  "markitdown",
  "pymupdf4llm",
  "liteparse",
  "paddle",
  "tika",
] as const;

const PARSE_ENGINE_BRAND_NAMES: Record<string, string> = {
  mineru: "MinerU",
  docling: "Docling",
  markitdown: "MarkItDown",
  pymupdf4llm: "PyMuPDF4LLM",
  liteparse: "LiteParse",
  paddle: "PaddleOCR",
  tika: "Apache Tika",
};

type TranslateFn = (key: string, options?: Record<string, unknown>) => string;

export function formatParseEngineLabel(
  engineId: string | null | undefined,
  t: TranslateFn,
): string {
  if (!engineId) return t("Global default");
  if (engineId === "text_only") return t("Text-only");
  return PARSE_ENGINE_BRAND_NAMES[engineId] || engineId;
}

export interface IndexingOverridesDraft {
  chunkSize: string;
  chunkOverlap: string;
  parseEngine: string;
}

export function validateIndexingOverridesDraft(
  draft: IndexingOverridesDraft,
  defaults: { chunkSize: number; chunkOverlap: number },
  t: TranslateFn,
  limits: { min: number; max: number } = { min: 64, max: 8192 },
): { overrides: KbIndexingOverrides; error: string | null } {
  const sizeRaw = draft.chunkSize.trim();
  const overlapRaw = draft.chunkOverlap.trim();
  const engineRaw = draft.parseEngine.trim();

  let chunkSize: number | null = null;
  if (sizeRaw !== "") {
    if (!/^\d+$/.test(sizeRaw)) {
      return {
        overrides: {},
        error: t("Chunk size must be an integer between {{min}} and {{max}}.", {
          min: limits.min,
          max: limits.max,
        }),
      };
    }
    chunkSize = Number(sizeRaw);
    if (chunkSize < limits.min || chunkSize > limits.max) {
      return {
        overrides: {},
        error: t("Chunk size must be an integer between {{min}} and {{max}}.", {
          min: limits.min,
          max: limits.max,
        }),
      };
    }
  }

  const effectiveSize = chunkSize ?? defaults.chunkSize;

  let chunkOverlap: number | null = null;
  if (overlapRaw !== "") {
    if (!/^\d+$/.test(overlapRaw)) {
      return {
        overrides: {},
        error: t(
          "Chunk overlap must be an integer between 0 and {{max}}.",
          { max: Math.max(0, effectiveSize - 1) },
        ),
      };
    }
    chunkOverlap = Number(overlapRaw);
    if (chunkOverlap < 0 || chunkOverlap >= effectiveSize) {
      return {
        overrides: {},
        error: t("Chunk overlap must be smaller than chunk size ({{size}}).", {
          size: effectiveSize,
        }),
      };
    }
  }

  return {
    overrides: {
      chunk_size: chunkSize,
      chunk_overlap: chunkOverlap,
      parse_engine: engineRaw || null,
    },
    error: null,
  };
}
