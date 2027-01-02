import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const webRoot = path.dirname(fileURLToPath(import.meta.url));
const sharedResolve = {
  alias: {
    "@": webRoot,
  },
};

// Non-UI `.spec.ts` files that reference browser globals or DOM matchers.
// Pure-logic `.spec.ts` files run in the `node` project to avoid spinning up
// jsdom and React testing setup per file.
const domTsSpecs = [
  "tests/auth-cache-account-boundary.spec.ts",
  "tests/calendar-task-start.spec.ts",
  "tests/failed-submission-account-isolation.spec.ts",
  "tests/note-code-block-language.spec.ts",
  "tests/note-prism-highlight.spec.ts",
  "tests/note-prism-parity.spec.ts",
  "tests/note-prism-perf.spec.ts",
  "tests/notes-clip-editing.spec.ts",
  "tests/pdf-page-geometry.spec.ts",
  "tests/reading-passage-prompts.spec.ts",
  "tests/reading-read-aloud-speech.spec.ts",
  "tests/session-failed-submission-cleanup.spec.ts",
  "tests/settings-scroll.spec.ts",
  "tests/shortcuts.spec.ts",
  "tests/workspace-scope.spec.ts",
];

export default defineConfig({
  resolve: sharedResolve,
  test: {
    clearMocks: true,
    restoreMocks: true,
    projects: [
      {
        resolve: sharedResolve,
        test: {
          name: "node",
          environment: "node",
          include: ["tests/**/*.spec.ts"],
          exclude: domTsSpecs,
          clearMocks: true,
          restoreMocks: true,
        },
      },
      {
        resolve: sharedResolve,
        test: {
          name: "jsdom",
          environment: "jsdom",
          environmentOptions: {
            jsdom: { url: "http://localhost/" },
          },
          setupFiles: ["./tests/setup/rendered.ts"],
          include: ["tests/**/*.spec.tsx", ...domTsSpecs],
          clearMocks: true,
          restoreMocks: true,
        },
      },
    ],
  },
});
