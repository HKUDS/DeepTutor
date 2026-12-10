import { describe, it, expect } from "vitest";
import { readFileSync, readdirSync, statSync } from "fs";
import { join } from "path";

const WEB_ROOT = join(__dirname, "..");
const LOCALES_DIR = join(WEB_ROOT, "locales");

const QUALITATIVE_HINT =
  "Practice questions do not open this gate \u2014 it opens when you explain the idea in your own words and your tutor records that. Your answers here still count as practice.";
const ATTEMPTS_EFFECTIVE =
  "Attempts ({{correct}}/{{effective}} effective, {{voided}} voided)";
const VOIDED_BADGE = "voided";
// Locale files are flat maps keyed by the English source string; a locale
// carries a string iff it has that source key. ko is a sparse locale on the
// fix/3226-objective-detail-voids baseline (7800dbb): it already lacks the
// qualitative hint key there, so claim (1) exempts it. The two new void-count
// keys (claim 2) still apply to every locale.
const SPARSE_LOCALES = new Set(["ko"]);

function localeDirs(): string[] {
  return readdirSync(LOCALES_DIR)
    .filter((d) => statSync(join(LOCALES_DIR, d)).isDirectory())
    .sort();
}

function loadApp(loc: string): Record<string, string> {
  const raw = readFileSync(join(LOCALES_DIR, loc, "app.json"), "utf-8");
  return JSON.parse(raw) as Record<string, string>;
}

describe("objective detail i18n integrity (PR #3259 rework)", () => {
  const locales = localeDirs();

  it("keeps 14 locales and restores the qualitative hint (non-sparse locales)", () => {
    expect(locales.length).toBe(14);
    for (const loc of locales) {
      if (SPARSE_LOCALES.has(loc)) continue;
      const app = loadApp(loc);
      expect(QUALITATIVE_HINT in app).toBe(true);
    }
  });

  it("adds the two void-count keys (attempts effective + voided) to every locale", () => {
    for (const loc of locales) {
      const app = loadApp(loc);
      expect(ATTEMPTS_EFFECTIVE in app).toBe(true);
      expect(VOIDED_BADGE in app).toBe(true);
    }
  });

  it("contains no U+FFFD replacement characters in locales or ObjectiveDetail.tsx", () => {
    for (const loc of locales) {
      const raw = readFileSync(join(LOCALES_DIR, loc, "app.json"), "utf-8");
      expect(raw.includes("\uFFFD")).toBe(false);
    }
    const tsx = readFileSync(
      join(WEB_ROOT, "components", "space", "learning", "ObjectiveDetail.tsx"),
      "utf-8",
    );
    expect(tsx.includes("\uFFFD")).toBe(false);
  });
});
