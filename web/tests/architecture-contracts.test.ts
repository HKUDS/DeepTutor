import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import test from "node:test";

const root = process.cwd();
const portablePath = (value: string) => value.replaceAll("\\", "/");
const sourceRoots = [
  "app",
  "components",
  "context",
  "features",
  "hooks",
  "lib",
  "shared",
];

function sourceFiles(relativeRoot: string): string[] {
  const start = path.join(root, relativeRoot);
  const result: string[] = [];
  const visit = (directory: string) => {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      const target = path.join(directory, entry.name);
      if (entry.isDirectory()) visit(target);
      else if (/\.(?:ts|tsx)$/.test(entry.name)) result.push(target);
    }
  };
  visit(start);
  return result;
}

const allSources = sourceRoots.flatMap(sourceFiles);

test("browser storage methods stay behind the shared boundary", () => {
  // These server-rendered inline scripts execute while HTML is parsed, before
  // the client storage module is available. Keep this exact-file exception
  // narrow; LanguageScript's read-only preference access is guarded below.
  const prepaintScripts = new Set([
    "components/ThemeScript.tsx",
    "components/LanguageScript.tsx",
  ]);
  const violations = allSources
    .filter((file) => !prepaintScripts.has(portablePath(path.relative(root, file))))
    .filter((file) => !portablePath(file).includes("shared/storage/"))
    .filter((file) =>
      /(?:window\.)?(?:localStorage|sessionStorage)\.(?:getItem|setItem|removeItem)/.test(
        fs.readFileSync(file, "utf8"),
      ),
    )
    .map((file) => portablePath(path.relative(root, file)));
  assert.deepEqual(violations, []);
});

test("language prepaint only reads the public UI language preference", () => {
  const source = fs.readFileSync(
    path.join(root, "components/LanguageScript.tsx"),
    "utf8",
  );
  // Exactly one direct storage reference, with a literal public key: no
  // computed keys, additional reads, session storage, or storage mutations.
  assert.deepEqual(source.match(/\b(?:localStorage|sessionStorage)\b/g), ["localStorage"]);
  assert.match(source, /localStorage\.getItem\(['"]deeptutor-language['"]\)/);
  assert.doesNotMatch(source, /\b(?:cookie|location|history|URLSearchParams|fetch|XMLHttpRequest|dt_token)\b/);
});

test("raw fetch is limited to the shared API client and media preview", () => {
  const allow = new Set([
    "shared/api/client.ts",
    "components/chat/preview/FilePreviewDrawer.tsx",
  ]);
  const violations = allSources
    .filter((file) => /\bfetch\(/.test(fs.readFileSync(file, "utf8")))
    .map((file) => portablePath(path.relative(root, file)))
    .filter((file) => !allow.has(file));
  assert.deepEqual(violations, []);
});

test("source modules cannot import Next route pages", () => {
  const violations = allSources
    .filter((file) =>
      /from\s+["'][^"']*\/page["']/.test(fs.readFileSync(file, "utf8")),
    )
    .map((file) => portablePath(path.relative(root, file)));
  assert.deepEqual(violations, []);
});

test("the canonical tooltip owns every tooltip role and guards import paths", () => {
  const roleOwners = allSources
    .filter((file) => /role=["']tooltip["']/.test(fs.readFileSync(file, "utf8")))
    .map((file) => portablePath(path.relative(root, file)));
  assert.deepEqual(roleOwners.sort(), [
    "shared/ui/Tooltip.tsx",
    "shared/ui/TooltipLayer.tsx",
  ].sort());
  assert.equal(fs.existsSync(path.join(root, "components/common/Tooltip.tsx")), false);
  assert.equal(fs.existsSync(path.join(root, "components/ui/Tooltip.tsx")), false);

  const legacyImports = allSources
    .filter((file) =>
      /@\/components\/(?:common|ui)\/Tooltip/.test(
        fs.readFileSync(file, "utf8"),
      ),
    )
    .map((file) => portablePath(path.relative(root, file)));
  assert.deepEqual(legacyImports, []);

  const eslintConfig = fs.readFileSync(path.join(root, "eslint.config.mjs"), "utf8");
  assert.match(eslintConfig, /no-restricted-imports/);
  assert.match(eslintConfig, /JSXAttribute\[name\.name='title'\]/);
});

test("the reading companion defers the activity viewer chunk", () => {
  const source = fs.readFileSync(
    path.join(
      root,
      "components/reading/workspace/ReadingCompanion.tsx",
    ),
    "utf8",
  );
  assert.match(source, /LazySessionViewerPanel/);
  assert.doesNotMatch(
    source,
    /from ["']@\/components\/chat\/home\/SessionViewerPanel["']/,
  );
});

test("tracked source contains no editor backups or generated trash", () => {
  const suspicious = execFileSync("git", ["ls-files", "web"], {
    cwd: path.dirname(root),
    encoding: "utf8",
  })
    .split("\n")
    .filter(Boolean)
    .filter(
      (file) =>
        /(?:~|\.bak|\.orig|\.rej)$/.test(file) || file.endsWith("/.DS_Store"),
    );
  assert.deepEqual(suspicious, []);
});
