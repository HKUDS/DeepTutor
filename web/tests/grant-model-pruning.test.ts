import test from "node:test";
import assert from "node:assert/strict";

import {
  countAssignedModels,
  pruneUnavailableModelGrants,
} from "../features/multi-user/grant-models";
import type {
  GrantPayload,
  MultiUserResources,
} from "../features/multi-user/types";

type Profiles = MultiUserResources["models"]["llm"];

function grantWith(llm: GrantPayload["models"]["llm"]): GrantPayload {
  return {
    version: 2,
    user_id: "u_1",
    models: { llm },
    knowledge_bases: [],
    skills: [],
    partners: [],
    enabled_tools: null,
    mcp_tools: null,
    exec_enabled: null,
    learning_policy: null,
  };
}

// The catalog after the admin deleted two models and added four new ones
// (the reproduction in #3084).
const PROFILES: Profiles = [
  {
    profile_id: "p_gemini",
    name: "Gemini",
    models: [
      { model_id: "m_new_1", name: "New 1" },
      { model_id: "m_new_2", name: "New 2" },
    ],
  },
  {
    profile_id: "p_openai",
    name: "OpenAI",
    models: [
      { model_id: "m_new_3", name: "New 3" },
      { model_id: "m_new_4", name: "New 4" },
    ],
  },
];

const STALE_GRANT = grantWith([
  {
    profile_id: "p_gemini",
    model_ids: ["m_flash", "m_pro", "m_new_1", "m_new_2"],
    source: "admin",
  },
  {
    profile_id: "p_openai",
    model_ids: ["m_new_3", "m_new_4"],
    source: "admin",
  },
  { profile_id: "p_deleted", model_ids: ["m_old"], source: "admin" },
]);

test("model count ignores models and profiles missing from the catalog", () => {
  assert.equal(countAssignedModels(STALE_GRANT, PROFILES), 4);
});

test("model count is zero before the catalog loads", () => {
  assert.equal(countAssignedModels(STALE_GRANT, null), 0);
});

test("pruning drops deleted model ids and deleted profiles", () => {
  const pruned = pruneUnavailableModelGrants(STALE_GRANT, PROFILES);
  assert.deepEqual(pruned.models.llm, [
    {
      profile_id: "p_gemini",
      model_ids: ["m_new_1", "m_new_2"],
      source: "admin",
    },
    {
      profile_id: "p_openai",
      model_ids: ["m_new_3", "m_new_4"],
      source: "admin",
    },
  ]);
  assert.equal(countAssignedModels(pruned, PROFILES), 4);
});

test("pruning removes an entry whose models were all deleted", () => {
  const grant = grantWith([
    { profile_id: "p_gemini", model_ids: ["m_flash"], source: "admin" },
  ]);
  assert.deepEqual(pruneUnavailableModelGrants(grant, PROFILES).models.llm, []);
});

test("pruning keeps profile-level entries whose profile still exists", () => {
  const grant = grantWith([
    { profile_id: "p_openai", source: "admin" },
    { profile_id: "p_deleted", source: "admin" },
  ]);
  assert.deepEqual(pruneUnavailableModelGrants(grant, PROFILES).models.llm, [
    { profile_id: "p_openai", source: "admin" },
  ]);
});

test("pruning leaves the grant untouched without a catalog", () => {
  assert.equal(pruneUnavailableModelGrants(STALE_GRANT, null), STALE_GRANT);
});

test("pruning does not mutate the input grant", () => {
  const before = JSON.stringify(STALE_GRANT);
  pruneUnavailableModelGrants(STALE_GRANT, PROFILES);
  assert.equal(JSON.stringify(STALE_GRANT), before);
});
