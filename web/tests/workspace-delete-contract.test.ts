import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

const SECTION = path.resolve(
  process.cwd(),
  "features/settings/sections/WorkspaceSettingsSection.tsx",
);
const API = path.resolve(process.cwd(), "lib/workspaces-api.ts");
const EN = path.resolve(process.cwd(), "locales/en/app.json");
const ZH = path.resolve(process.cwd(), "locales/zh/app.json");

test("archived workspaces can be deleted from workspace settings", () => {
  const section = readFileSync(SECTION, "utf8");
  const api = readFileSync(API, "utf8");

  // The delete action is offered only when capabilities.manage_workspaces allows it, for archived workspaces, and
  // goes through an explicit confirmation before calling the API.
  assert.match(section, /capabilities\.manage_workspaces && <Tooltip label=\{t\('Delete workspace'\)\}/);
  assert.match(section, /role="alertdialog" aria-label=\{t\('Delete workspace'\)\}/);
  assert.match(section, /deleteWorkspace\(row\.workspace_id\)/);
  assert.match(api, /export async function deleteWorkspace/);
  assert.match(api, /\{ method: 'DELETE' \}/);
});

test("delete workspace copy stays in sync across locales", () => {
  const en = JSON.parse(readFileSync(EN, "utf8")) as Record<string, unknown>;
  const zh = JSON.parse(readFileSync(ZH, "utf8")) as Record<string, unknown>;
  const keys = [
    "Delete workspace",
    'Delete "{{name}}"?',
    "This removes the workspace from DeepTutor and cannot be undone. Its folder and files stay on disk at {{path}}, but its conversations will no longer be accessible here.",
  ];

  for (const key of keys) {
    assert.equal(typeof en[key], "string", `missing English copy: ${key}`);
    assert.equal(typeof zh[key], "string", `missing Chinese copy: ${key}`);
  }
});
