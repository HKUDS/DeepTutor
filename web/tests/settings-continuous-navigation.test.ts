import test from "node:test";
import assert from "node:assert/strict";
import {
  settingsAnchorHref,
  storagePathFor,
  SETTINGS_CATEGORIES,
} from "../features/settings/navigation/settings-nav";
import {
  legacySettingsDestination,
  visibleSettingsPages,
  settingsPageFamily,
  SETTINGS_PAGE_GROUPS,
} from "../features/settings/navigation/settings-pages";
import { settingsAccessFromAuthStatus } from "../features/settings/navigation/settings-access";

const admin = {
  resolved: true,
  hideAdminOnly: false,
  showLearnerOnly: false,
  showGuardianOnly: false,
  showDataMigration: true,
};

test("legacy settings bookmarks resolve to independent pages, preserving profile links", () => {
  assert.equal(legacySettingsDestination("", ""), "/settings/general");
  assert.equal(legacySettingsDestination("#overview", ""), "/settings/general");
  assert.equal(
    legacySettingsDestination("#document-parsing", ""),
    "/settings/knowledge",
  );
  assert.equal(
    legacySettingsDestination("#llm?profile=old%20id", ""),
    "/settings/llm?profile=old+id",
  );
  assert.equal(
    legacySettingsDestination("#llm", "?profile=old-id"),
    "/settings/llm?profile=old-id",
  );
  assert.equal(legacySettingsDestination("#%invalid", ""), "/settings/general");
  for (const category of SETTINGS_CATEGORIES) {
    for (const leaf of category.children ?? [category]) {
      assert.equal(
        legacySettingsDestination(`#${leaf.key}`, ""),
        settingsAnchorHref(leaf.key),
      );
    }
  }
});

test("every available setting is reachable through a navigation family", () => {
  const reachable = new Set(
    SETTINGS_PAGE_GROUPS.flatMap(group =>
      group.keys.flatMap(settingsPageFamily),
    ),
  );
  for (const page of visibleSettingsPages({
    ...admin,
    showLearnerOnly: true,
    showGuardianOnly: true,
  })) {
    assert.ok(reachable.has(page.key), page.key);
  }
});

test("restricted pages stay hidden, including when searched or linked directly", () => {
  const keys = visibleSettingsPages({
    ...admin,
    hideAdminOnly: true,
    showLearnerOnly: true,
  }).map(page => page.key);
  assert.ok(keys.includes("learner-profile"));
  assert.ok(!keys.includes("guardian"));
  assert.ok(!keys.includes("attachments"));
  assert.ok(!keys.includes("agent-codex"));
  assert.ok(!keys.includes("memory"));
});

test("unrestricted accounts can migrate learning data but learner policies cannot", () => {
  const account = { enabled: true, authenticated: true, is_admin: false };
  const canMigrate = (access: ReturnType<typeof settingsAccessFromAuthStatus>) =>
    visibleSettingsPages(access).some(page => page.key === "data-migration");
  assert.ok(canMigrate(settingsAccessFromAuthStatus({ ...account, preset: "standard" })));
  assert.ok(canMigrate(settingsAccessFromAuthStatus({ ...account, enabled: false })));
  assert.ok(!canMigrate(settingsAccessFromAuthStatus({ ...account, preset: "learner" })));
  assert.ok(!canMigrate(settingsAccessFromAuthStatus({
    ...account,
    preset: "custom",
    learning_policy: {
      age_band: "teen", locked_persona: "tutor", allowed_capabilities: [], default_capability: "chat",
    },
  })));
  assert.ok(!canMigrate(settingsAccessFromAuthStatus(null)));
});

test("settings routes expose their configuration storage destinations", () => {
  assert.equal(storagePathFor("/settings/workspace"), "data/user/.runtime/workspaces.sqlite3");
  for (const [key, file] of Object.entries({
    network: "system.json",
    connections: "model_catalog.json",
    llm: "model_catalog.json",
    "model-config": "model_catalog.json · system.json · agents.yaml · main.yaml",
    embedding: "model_catalog.json",
    knowledge: "document_parsing.json",
    general: "interface.json",
    "agent-codex": "subagent.json",
  }))
    assert.equal(
      storagePathFor(`/settings/${key}`),
      `data/user/settings/${file}`,
    );
  assert.equal(
    storagePathFor("/settings", "network"),
    "data/user/settings/system.json",
  );
  assert.equal(storagePathFor("/settings/about"), null);
});


test("voice and generation have independent pages and legacy destinations", () => {
  const keys = visibleSettingsPages(admin).map(page => page.key);
  assert.ok(keys.includes("voice"));
  assert.ok(keys.includes("multimodal"));
  for (const key of ["tts", "stt"]) {
    assert.equal(settingsAnchorHref(key), "/settings/voice");
    assert.equal(legacySettingsDestination(`#${key}`, "?profile=saved"), "/settings/voice?profile=saved");
  }
  for (const key of ["image", "video", "imagegen", "videogen"]) {
    assert.equal(settingsAnchorHref(key), "/settings/multimodal");
  }
  for (const key of ["voice", "multimodal", "tts", "stt", "imagegen", "videogen"]) {
    assert.equal(storagePathFor(`/settings/${key}`), "data/user/settings/model_catalog.json");
  }
});
