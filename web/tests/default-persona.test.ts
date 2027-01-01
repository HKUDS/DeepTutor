import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import { resolveDefaultPersona } from "../lib/default-persona";

test("default persona resolves only to a persona that still exists", () => {
  assert.equal(resolveDefaultPersona("teacher", ["teacher", "peer"]), "teacher");
  // Deleted since it was saved: fall back to Default, never a dangling name.
  assert.equal(resolveDefaultPersona("ghost", ["teacher", "peer"]), "");
  assert.equal(resolveDefaultPersona("", ["teacher"]), "");
  assert.equal(resolveDefaultPersona(undefined, ["teacher"]), "");
  assert.equal(resolveDefaultPersona(42, ["teacher"]), "");
});

test("default persona copy is present in every locale catalog", () => {
  const localesRoot = path.join(process.cwd(), "locales");
  const keys = [
    "Default persona",
    "Persona for new chats",
    "The persona new chats start with. You can still change or clear it in any conversation; existing conversations keep theirs.",
    "No persona",
  ];
  for (const locale of fs.readdirSync(localesRoot)) {
    const catalog = JSON.parse(
      fs.readFileSync(path.join(localesRoot, locale, "app.json"), "utf8"),
    ) as Record<string, string>;
    for (const key of keys) {
      assert.ok(catalog[key], `${locale} is missing ${JSON.stringify(key)}`);
    }
  }
});

test("settings source contract: default persona lives on the Conversation page", () => {
  const starters = fs.readFileSync(
    path.join(
      process.cwd(),
      "features",
      "settings",
      "sections",
      "StartersSettingsSection.tsx",
    ),
    "utf8",
  );
  assert.match(starters, /DefaultPersonaSection/);

  const section = fs.readFileSync(
    path.join(process.cwd(), "components", "settings", "DefaultPersonaSection.tsx"),
    "utf8",
  );
  assert.match(section, /registerExtension\("default-persona"/);
  assert.match(section, /EXTENSION_ENDPOINTS\["default-persona"\]/);
});

test("chat source contract: untouched drafts adopt the default, explicit picks win", () => {
  const adapter = fs.readFileSync(
    path.join(process.cwd(), "features", "chat", "ChatStateAdapter.tsx"),
    "utf8",
  );
  assert.match(adapter, /APPLY_DEFAULT_PERSONA/);
  assert.match(adapter, /personaSelectionExplicit: true/);
  assert.match(adapter, /fetchDefaultPersona\(\)/);
  assert.match(adapter, /resetDefaultPersonaCache\(\)/);
});
