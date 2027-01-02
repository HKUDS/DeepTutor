import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import {
  countSelectedLlmModels,
  pruneStaleLlmModelGrants,
} from "../features/multi-user/model-grants";
import type { MultiUserResources } from "../features/multi-user/types";

const availableProfiles: MultiUserResources["models"]["llm"] = [
  {
    profile_id: "prof-gemini",
    name: "Gemini",
    models: [{ model_id: "m-flash-38", name: "gemini-3.8-flash" }],
  },
  {
    profile_id: "prof-kilo",
    name: "Kilo Code",
    models: [
      { model_id: "m-gpt-62", name: "openai/gpt-6.2-sol" },
      { model_id: "m-ds-41", name: "deepseek/deepseek-v4.1-flash" },
    ],
  },
];

test("pruneStaleLlmModelGrants removes deleted profiles and deleted model IDs", () => {
  const grants = [
    {
      profile_id: "prof-deleted",
      model_ids: ["m-old-25-flash"],
      source: "admin",
    },
    {
      profile_id: "prof-gemini",
      model_ids: ["m-old-25-pro", "m-flash-38"],
      source: "admin",
    },
    {
      profile_id: "prof-kilo",
      model_ids: ["m-gpt-62", "m-ds-41"],
      source: "admin",
    },
  ];

  const pruned = pruneStaleLlmModelGrants(grants, availableProfiles);
  assert.deepEqual(pruned, [
    {
      profile_id: "prof-gemini",
      model_ids: ["m-flash-38"],
      source: "admin",
    },
    {
      profile_id: "prof-kilo",
      model_ids: ["m-gpt-62", "m-ds-41"],
      source: "admin",
    },
  ]);
});

test("countSelectedLlmModels excludes deleted models once resources are loaded", () => {
  const grants = [
    { profile_id: "prof-deleted-1", model_ids: ["m-1"], source: "admin" },
    { profile_id: "prof-deleted-2", model_ids: ["m-2"], source: "admin" },
    { profile_id: "prof-gemini", model_ids: ["m-flash-38"], source: "admin" },
    {
      profile_id: "prof-kilo",
      model_ids: ["m-gpt-62", "m-ds-41"],
      source: "admin",
    },
  ];

  // Before resources load, falls back to raw count.
  assert.equal(countSelectedLlmModels(grants, null), 5);
  // Once resources load, only the 3 active models are counted.
  assert.equal(countSelectedLlmModels(grants, availableProfiles), 3);
});

test("GrantEditor wires stale-model pruning into summary count and save()", () => {
  const source = readFileSync(
    path.resolve(
      process.cwd(),
      "features/multi-user/components/GrantEditor.tsx",
    ),
    "utf8",
  );
  assert.match(source, /countSelectedLlmModels\(grant\.models\.llm,\s*resources\?\.models\.llm\)/);
  assert.match(source, /pruneStaleLlmModelGrants\(\s*grant\.models\.llm,\s*resources\.models\.llm/);
});
