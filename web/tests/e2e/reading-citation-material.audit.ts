import { sourceModuleInventory } from "./fixtures/modules";
import { emptyLearningIndex } from "./fixtures/learning-index";
import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { emptyTaskBoard } from "./fixtures/task-board";

const MATERIAL_A = "aaaaaaaaaaaaaaaa";
const MATERIAL_B = "bbbbbbbbbbbbbbbb";
const SESSION_ID = "citation-material-regression";
const WORKSPACE_ID = "citation-material-workspace";

function material(materialId: string, title: string) {
  return {
    material_id: materialId,
    filename: `${title}.md`,
    unit: "section",
    unit_count: 2,
    mime: "text/markdown",
    title,
    byte_size: 256,
    char_count: 128,
    created_at: 1,
    has_raw_view: false,
    render_mode: "text",
    revision: 4,
    annotation_count: 0,
    outline: [],
    outline_text: "",
    unit_refs: [],
  };
}

const materialA = material(MATERIAL_A, "Source material A");
const materialB = material(MATERIAL_B, "Current material B");

function libraryMaterial(materialId: string, title: string) {
  return {
    material_id: materialId,
    content_id: materialId,
    filename: `${title}.md`,
    title,
    source_kind: "file",
    source_url: "",
    mime: "text/markdown",
    render_mode: "text",
    cover_url: "",
    duration_seconds: 0,
    status: "ready",
    progress: 0,
    error_code: "",
    error_detail: "",
    created_at: 1,
    updated_at: 2,
    last_opened_at: 2,
    size_bytes: 256,
    unit_count: 2,
    collections: [],
  };
}

const workspace = {
  workspace_id: WORKSPACE_ID,
  title: "Citation material regression",
  description: "",
  active_material_id: MATERIAL_B,
  created_at: 1,
  updated_at: 2,
  tabs: [
    {
      material: libraryMaterial(MATERIAL_A, "Source material A"),
      tab_order: 0,
      pinned: false,
      opened: true,
      added_at: 1,
    },
    {
      material: libraryMaterial(MATERIAL_B, "Current material B"),
      tab_order: 1,
      pinned: false,
      opened: true,
      added_at: 2,
    },
  ],
};

test.beforeEach(async ({ page }) => {
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/modules") return route.fulfill({ json: sourceModuleInventory });
    const json = (payload: unknown, status = 200) =>
      route.fulfill({ status, json: payload });

    if (path === "/api/dashboard/learning-index") return json(emptyLearningIndex);
    if (path === "/api/partners" || path === "/api/partner-groups") return json([]);
    if (path === "/api/task-board") return json(emptyTaskBoard);
    if (path === "/api/auth/status") {
      return json({ enabled: false, authenticated: true });
    }
    if (path === "/api/settings/ui") return json({ language: "en" });
    if (path === "/api/dashboard/suggestions") {
      return json({ suggestions: [], stale: false });
    }
    if (path === "/api/settings/llm-options") {
      return json({
        active: { profile_id: "p", model_id: "m" },
        options: [
          {
            profile_id: "p",
            model_id: "m",
            profile_name: "Profile",
            model_name: "Model",
            model: "model",
            provider: "provider",
            is_active_default: true,
          },
        ],
      });
    }
    if (path === `/api/sessions/${SESSION_ID}`) {
      return json({
        id: SESSION_ID,
        session_id: SESSION_ID,
        title: "Citation material regression",
        created_at: 1,
        updated_at: 2,
        status: "idle",
        preferences: { capability: "immersive_reading" },
        active_turns: [],
        messages: [
          {
            id: 1,
            session_id: SESSION_ID,
            role: "user",
            content: "Where is the source passage?",
            capability: "immersive_reading",
            events: [],
            attachments: [],
            metadata: {
              request_snapshot: {
                content: "Where is the source passage?",
                capability: "immersive_reading",
                enabledTools: [],
                knowledgeBases: [],
                language: "en",
                readingMaterialId: MATERIAL_A,
                readingMaterialRevision: 4,
              },
            },
            created_at: 1,
            parent_message_id: null,
          },
          {
            id: 2,
            session_id: SESSION_ID,
            role: "assistant",
            content: "The grounded passage is here [p.2]. A guess is [p.1].",
            capability: "immersive_reading",
            attachments: [],
            created_at: 2,
            parent_message_id: 1,
            events: [
              {
                type: "tool_result",
                source: "chat",
                stage: "responding",
                content: "Read section 2",
                timestamp: 1,
                metadata: {
                  tool: "read_material",
                  tool_metadata: {
                    material_id: MATERIAL_A,
                    material_revision: 4,
                    locators: [2],
                  },
                },
              },
            ],
          },
        ],
      });
    }
    if (path === "/api/sessions") return json({ sessions: [] });
    if (path === "/api/reading/supported-formats") {
      return json({
        extensions: [".md"],
        max_bytes: 1024,
        raw_view_extensions: [],
      });
    }
    if (path === "/api/reading/extensions") return json([]);
    if (path === `/api/reading/workspaces/${WORKSPACE_ID}`) {
      return json({ workspace, sessions: [] });
    }
    if (path === `/api/reading/workspaces/${WORKSPACE_ID}/sessions`) {
      return json({ sessions: [] });
    }
    if (path === "/api/reading/materials") {
      return json([materialB, materialA]);
    }
    if (path === `/api/reading/materials/${MATERIAL_A}`) return json(materialA);
    if (path === `/api/reading/materials/${MATERIAL_B}`) return json(materialB);
    if (path.endsWith("/annotations")) return json([]);
    const unit = /\/api\/reading\/materials\/([^/]+)\/units\/(\d+)/.exec(path);
    if (unit) {
      const [, materialId, locator] = unit;
      return json({
        locator: Number(locator),
        unit: "section",
        text:
          materialId === MATERIAL_A
            ? `# Source A section ${locator}\n\nVerified source material text.`
            : `# Current B section ${locator}\n\nWrong material text.`,
      });
    }
    return json({});
  });
});

test("inline edits stay inside the reading companion as it narrows", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 850 });
  await page.goto(`/learning/reading/${WORKSPACE_ID}/sessions/${SESSION_ID}`, { waitUntil: "domcontentloaded" });
  const message = page.locator('.dt-reading-companion [data-chat-message-role="user"]');
  await message.getByRole("button", { name: "Edit", exact: true }).click();
  const draft = message.getByRole("textbox");
  await expect(draft).toHaveValue("Where is the source passage?");

  const editorWidth = () => draft.evaluate((el) => el.getBoundingClientRect().width);
  const initialWidth = await editorWidth();
  await page.getByRole("separator", { name: "Resize reading companion" }).press("Home");
  await expect.poll(editorWidth).toBeLessThan(initialWidth);
  await expect.poll(() => message.evaluate((row) => {
    const bounds = row.getBoundingClientRect();
    const editor = row.querySelector("textarea")!.parentElement!.getBoundingClientRect();
    return editor.left >= bounds.left - 1 && editor.right <= bounds.right + 1;
  })).toBe(true);
});

test("historical citation reopens its turn material and unsupported locator stays plain", async ({
  page,
}) => {
  await page.goto(`/learning/reading/${WORKSPACE_ID}/sessions/${SESSION_ID}`, { waitUntil: "domcontentloaded" });

  await expect(page.getByRole("link", { name: "p.2" })).toHaveAttribute(
    "href",
    `#dt-material-${MATERIAL_A}-revision-4-locator-2`,
  );
  await expect(page.getByRole("link", { name: "p.1" })).toHaveCount(0);

  await expect(page.getByText("Wrong material text.")).toBeVisible();

  await page.getByRole("link", { name: "p.2" }).click();
  await expect(page.getByText("Verified source material text.")).toBeVisible();
  await expect(page.getByText("Wrong material text.")).toHaveCount(0);
});


test("downloads the persisted reading conversation as Markdown", async ({ page }) => {
  await page.goto(`/learning/reading/${WORKSPACE_ID}/sessions/${SESSION_ID}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("link", { name: "p.2" })).toBeVisible();
  await page.getByRole("button", { name: "More", exact: true }).click();
  const exported = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download Markdown", exact: true }).click();
  const download = await exported;
  expect(download.suggestedFilename()).toMatch(/\.md$/);
  const downloadedPath = await download.path();
  expect(downloadedPath).not.toBeNull();
  const markdown = await readFile(downloadedPath!, "utf8");
  expect(markdown).toContain("Where is the source passage?");
  expect(markdown).toContain("The grounded passage is here [p.2]. A guess is [p.1].");
});

test("wraps unbroken text inside the reading companion", async ({ page }) => {
  const content = `https://example.org/papers/${"a".repeat(64)}\n${"0123456789".repeat(10)}`;
  await page.route((url) => url.pathname === `/api/sessions/${SESSION_ID}`, (route) =>
    route.fulfill({
      json: {
        id: SESSION_ID,
        session_id: SESSION_ID,
        preferences: { capability: "immersive_reading" },
        messages: [{ id: 1, role: "user", content, parent_message_id: null }],
      },
    }),
  );
  await page.setViewportSize({ width: 1366, height: 850 });
  await page.goto(`/learning/reading/${WORKSPACE_ID}/sessions/${SESSION_ID}`, { waitUntil: "domcontentloaded" });
  const bubble = page.locator('.dt-reading-companion [data-turn-bubble="true"]');
  await expect(bubble).toHaveText(content);
  await page.getByRole("separator", { name: "Resize reading companion" }).press("Home");

  await expect.poll(() => bubble.evaluate((el) => {
    const row = el.closest("[data-turn-key]")!.getBoundingClientRect();
    const box = el.getBoundingClientRect();
    return Math.max(row.left - box.left, box.right - row.right, el.scrollWidth - el.clientWidth);
  })).toBeLessThanOrEqual(1);
});
