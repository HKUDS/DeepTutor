import { describe, expect, it } from "vitest";
import {
  formatParseEngineLabel,
  validateIndexingOverridesDraft,
} from "../components/knowledge/indexing-params-helpers";

const t = (key: string, options?: Record<string, unknown>) => {
  if (!options) return key;
  return Object.entries(options).reduce(
    (acc, [k, v]) => acc.replace(`{{${k}}}`, String(v)),
    key,
  );
};

describe("indexing-params-helpers", () => {
  it("formats parse engine labels consistently", () => {
    expect(formatParseEngineLabel(null, t)).toBe("Global default");
    expect(formatParseEngineLabel("text_only", t)).toBe("Text-only");
    expect(formatParseEngineLabel("mineru", t)).toBe("MinerU");
    expect(formatParseEngineLabel("pymupdf4llm", t)).toBe("PyMuPDF4LLM");
  });

  it("accepts empty draft fields as inheriting global defaults", () => {
    const res = validateIndexingOverridesDraft(
      { chunkSize: "  ", chunkOverlap: "", parseEngine: "" },
      { chunkSize: 512, chunkOverlap: 50 },
      t,
    );
    expect(res.error).toBeNull();
    expect(res.overrides).toEqual({
      chunk_size: null,
      chunk_overlap: null,
      parse_engine: null,
    });
  });

  it("validates chunk size bounds and overlap against effective chunk size", () => {
    expect(
      validateIndexingOverridesDraft(
        { chunkSize: "32", chunkOverlap: "", parseEngine: "" },
        { chunkSize: 512, chunkOverlap: 50 },
        t,
      ).error,
    ).toContain("64");

    // Overlap compared against global chunkSize (512) when chunkSize draft is empty.
    expect(
      validateIndexingOverridesDraft(
        { chunkSize: "", chunkOverlap: "512", parseEngine: "" },
        { chunkSize: 512, chunkOverlap: 50 },
        t,
      ).error,
    ).toContain("512");

    // Overlap compared against overridden chunkSize (256) when specified.
    expect(
      validateIndexingOverridesDraft(
        { chunkSize: "256", chunkOverlap: "256", parseEngine: "" },
        { chunkSize: 512, chunkOverlap: 50 },
        t,
      ).error,
    ).toContain("256");

    const ok = validateIndexingOverridesDraft(
      { chunkSize: "256", chunkOverlap: "32", parseEngine: "mineru" },
      { chunkSize: 512, chunkOverlap: 50 },
      t,
    );
    expect(ok.error).toBeNull();
    expect(ok.overrides).toEqual({
      chunk_size: 256,
      chunk_overlap: 32,
      parse_engine: "mineru",
    });
  });
});
