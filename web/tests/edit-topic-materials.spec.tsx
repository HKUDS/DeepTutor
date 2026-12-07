import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import type { MasteryTopic } from "@/lib/learning-api";

const h = vi.hoisted(() => {
  const kbCandidate = {
    key: '["", "knowledge_base", "account:kb:精算模型与数据分析"]',
    kind: "knowledge_base" as const,
    sourceId: "account:kb:精算模型与数据分析",
    label: "精算模型与数据分析",
    detail: "",
    available: true,
  };
  const bookCandidate = {
    key: '["", "book", "book-1"]',
    kind: "book" as const,
    sourceId: "book-1",
    label: "Risk management reader",
    detail: "",
    available: true,
  };
  const library = {
    books: [bookCandidate],
    notebooks: [],
    knowledgeBases: [kbCandidate],
    chats: [],
    questionSets: [],
    drafts: [],
    partners: [],
    failures: [],
  };
  return { kbCandidate, bookCandidate, library, updateSources: vi.fn() };
});

vi.mock("@/hooks/useTopicSourceLibrary", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/hooks/useTopicSourceLibrary")>();
  return {
    ...actual,
    useTopicSourceLibrary: () => ({
      library: h.library,
      loading: false,
      candidates: [h.kbCandidate, h.bookCandidate],
      childLists: {},
      loadChildren: vi.fn(),
    }),
    hydrateTopicSource: async (candidate: (typeof h.library)["books"][number]) => ({
      kind: candidate.kind,
      source_id: candidate.sourceId,
      label: candidate.label,
      excerpt: "",
      available: true,
    }),
  };
});

vi.mock("@/lib/learning-api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/learning-api")>();
  return {
    ...actual,
    updateMasteryTopicSources: h.updateSources,
  };
});

const topic = {
  path_id: "topic_test",
  path_revision: 4,
  name: "Two subjects",
  sources: [
    {
      id: "source_goal",
      kind: "goal",
      source_id: "",
      label: "Learning goal",
      excerpt: "Pass the exam",
      position: 0,
      available: true,
      metadata: {},
      created_at: 0,
    },
    {
      id: "source_kb",
      kind: "knowledge_base",
      source_id: "精算模型与数据分析",
      label: "精算模型与数据分析",
      excerpt: "",
      position: 1,
      available: true,
      metadata: {},
      created_at: 0,
    },
  ],
} as unknown as MasteryTopic;

initI18n("en");

it("preselects stored materials and saves the edited list", async () => {
  h.updateSources.mockResolvedValue(topic);
  const onSaved = vi.fn();
  const { EditTopicMaterialsDialog } = await import(
    "@/components/space/learning/EditTopicMaterialsDialog"
  );

  render(
    <EditTopicMaterialsDialog
      topic={topic}
      onClose={vi.fn()}
      onSaved={onSaved}
      returnFocusRef={{ current: null }}
    />,
  );

  expect(
    screen.getByRole("button", { name: /精算模型与数据分析/ }),
  ).toHaveAttribute("aria-pressed", "true");

  fireEvent.click(screen.getByRole("tab", { name: /Books/ }));
  fireEvent.click(
    screen.getByRole("button", { name: /Risk management reader/ }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Save" }));

  await waitFor(() => expect(h.updateSources).toHaveBeenCalledTimes(1));
  expect(h.updateSources).toHaveBeenCalledWith("topic_test", [
    {
      // The pick carries the library's qualified id, and the stored row's id
      // survives the spelling change because identity is compared by name.
      id: "source_kb",
      kind: "knowledge_base",
      source_id: "account:kb:精算模型与数据分析",
      label: "精算模型与数据分析",
      excerpt: "",
      available: true,
    },
    {
      kind: "book",
      source_id: "book-1",
      label: "Risk management reader",
      excerpt: "",
      available: true,
    },
  ], 4);
  await waitFor(() => expect(onSaved).toHaveBeenCalledWith(topic));
});
