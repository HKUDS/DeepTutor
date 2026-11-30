import { expect, test, type Page } from "@playwright/test";

import { sourceModuleInventory } from "./fixtures/modules";

const SESSION = "perf-audit";
const EXTERNAL_IMAGE = "https://cdn.example.test/chat-audit.png";

type MockOptions = {
  delayMs?: number;
  fail?: boolean;
  localImage?: boolean;
};

function message(
  id: number,
  role: "user" | "assistant",
  content: string,
  parent: number | null,
) {
  return {
    id,
    session_id: SESSION,
    role,
    content,
    capability: "chat",
    events: [],
    attachments: [],
    metadata: {},
    created_at: 1 + id,
    parent_message_id: parent,
  };
}

function session(options: MockOptions = {}) {
  const messages = [
    message(1, "user", "Explain eigenvalues briefly.", null),
    message(
      2,
      "assistant",
      [
        "Eigenvectors keep their direction when a matrix is applied: $A v = \\lambda v$.",
        "",
        "![External diagram](https://cdn.example.test/chat-audit.png)",
        "",
        ...(options.localImage ? ["![Local mark](/brand/black-logo.png)", ""] : []),
        "```python",
        "value = 3",
        "print(value)",
        "```",
        "",
        "```brainfuck",
        "++[>++<-]",
        "```",
      ].join("\n"),
      1,
    ),
    message(3, "user", "Show one more example.", 2),
    message(4, "assistant", "A two-by-two matrix can have two real eigenvalues.", 3),
    message(5, "user", "What about repeated eigenvalues?", 4),
    message(6, "assistant", "The geometry changes, but the definition does not.", 5),
  ];
  return {
    id: SESSION,
    session_id: SESSION,
    title: "Chat audit fixture",
    status: "idle",
    created_at: 1,
    updated_at: 2,
    preferences: { capability: "chat", language: "en" },
    active_turns: [],
    leaf_message_id: 6,
    selected_leaf_message_id: 6,
    message_count: messages.length,
    messages,
  };
}

async function mockApi(page: Page, options: MockOptions = {}) {
  await page.addInitScript(() => {
    localStorage.setItem("deeptutor.ui-layout", "modern");
    localStorage.setItem("deeptutor-language", "en");
    localStorage.setItem("deeptutor-response-language", "en");
    localStorage.setItem("deeptutor-theme", "light");
    (window as unknown as { __perfCls: number }).__perfCls = 0;
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          if (!(entry as PerformanceEntry & { hadRecentInput?: boolean }).hadRecentInput) {
            (window as unknown as { __perfCls: number }).__perfCls +=
              (entry as PerformanceEntry & { value?: number }).value ?? 0;
          }
        }
      }).observe({ type: "layout-shift", buffered: true });
    } catch {
      // Layout-shift timing is Chromium-only; the test still covers DOM state.
    }
  });

  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const json = (payload: unknown) => route.fulfill({ json: payload });

    if (path === "/api/modules") return json(sourceModuleInventory);
    if (path === "/api/auth/status")
      return json({ enabled: false, authenticated: true, is_admin: true });
    if (path === "/api/settings/page-customization")
      return json({
        chat: {
          hidden_modes: [],
          controls: { skills: true, mcp: true, partners: true, preferences: true, voice: true },
          starters: {},
        },
        learning: { hidden_features: [] },
      });
    if (path === "/api/settings/ui" || path === "/api/settings")
      return json({
        ui: { theme: "light", language: "en", response_language: "en" },
        providers: { llm: [] },
        catalog: { version: 1, connections: [], services: {} },
      });
    if (path === "/api/settings/llm-options") return json({ options: [], active: null });
    if (path === "/api/settings/workspace/resources")
      return json({ skills: [], mcp: [], knowledge_bases: [] });
    if (path === "/api/settings/workspace/registrations") return json({ workspaces: [] });
    if (path === "/api/dashboard/suggestions")
      return json({
        suggestions: [
          {
            label: "Practice eigenvalues with a small matrix",
            prompt: "Give me three short eigenvalue exercises, easiest first.",
          },
        ],
        stale: false,
        status: "ready",
      });
    if (path === "/api/capabilities/registered")
      return json({
        capabilities: [
          "chat",
          "deep_solve",
          "ask_questions",
          "deep_question",
          "deep_research",
          "visualize",
          "video_lesson",
        ],
      });
    if (path === "/api/sessions") return json({ sessions: [{ ...session(), messages: undefined, message_count: 6 }] });
    if (path === `/api/sessions/${SESSION}`) {
      if (options.delayMs) await new Promise((resolve) => setTimeout(resolve, options.delayMs));
      if (options.fail) return route.fulfill({ status: 500, json: { detail: "audit failure" } });
      return json(session(options));
    }
    if (path === "/api/task-board")
      return json({
        cards: [],
        session_links: [],
        colors: { todo: "#2563eb", doing: "#a16207", done: "#15803d" },
        revision: 0,
      });
    if (path === "/api/calendar/events") return json({ occurrences: [], revision: 0 });
    if (path === "/api/task-board/events" || path === "/api/calendar/stream")
      return route.fulfill({ status: 204, body: "" });
    if (path.includes("partners") || path.includes("partner-groups")) return json([]);
    if (path.includes("knowledge")) return json({ knowledge_bases: [] });
    if (path.includes("folders")) return json({ folders: [] });
    if (path.includes("tags")) return json({ tags: [] });
    if (path.includes("activities")) return json({ activities: [] });
    if (path.includes("settings")) return json({});
    return route.fulfill({ status: 404, json: {} });
  });
}

test.describe("chat layout stability", () => {
  test("a session URL paints its shell first and keeps the composer width", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await mockApi(page, { delayMs: 3000 });
    await page.goto(`/chat/${SESSION}`, { waitUntil: "domcontentloaded" });

    await page.locator(".dt-composer-surface").waitFor({ state: "visible", timeout: 15000 });
    await expect(page.getByText(/Loading conversation/)).toBeVisible();
    await expect(page.locator('[data-chat-empty-state="true"]')).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Explain" })).toHaveCount(0);
    const whileLoading = await page.locator(".dt-composer-surface").boundingBox();

    await page.locator(".md-renderer").first().waitFor({ state: "visible" });
    await page.waitForTimeout(900);
    const afterLoad = await page.locator(".dt-composer-surface").boundingBox();

    expect(whileLoading).not.toBeNull();
    expect(afterLoad).not.toBeNull();
    expect(Math.abs(whileLoading!.width - afterLoad!.width)).toBeLessThanOrEqual(1);
    expect(Math.abs(whileLoading!.y - afterLoad!.y)).toBeLessThanOrEqual(1);

    const cls = await page.evaluate(
      () => (window as unknown as { __perfCls: number }).__perfCls,
    );
    expect(cls).toBeLessThan(0.1);
  });

  test("a failed session keeps Retry primary and hides the starter row", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await mockApi(page, { delayMs: 50, fail: true });
    await page.goto(`/chat/${SESSION}`, { waitUntil: "domcontentloaded" });

    await expect(page.getByText("Failed to load session", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Retry", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Explain" })).toHaveCount(0);
  });
});

test.describe("chat accessibility", () => {
  test("the sidebar tablist does not contain tooltip-role descendants", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await mockApi(page);
    await page.goto("/chat", { waitUntil: "domcontentloaded" });
    const tablist = page.locator('div[role="tablist"]');
    await expect(tablist).toBeVisible();
    await expect(tablist.locator('[role="tooltip"]')).toHaveCount(0);
    await expect(tablist.locator("[aria-describedby]").first()).toHaveCount(1);
  });

  test("turn navigator targets are at least 24 by 24", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await mockApi(page);
    await page.goto(`/chat/${SESSION}`, { waitUntil: "domcontentloaded" });
    await page.locator(".md-renderer").first().waitFor({ state: "visible" });
    const ticks = page.locator("[data-tick]");
    await expect(ticks).toHaveCount(3);
    const boxes = await ticks.evaluateAll((nodes) =>
      nodes.map((node) => {
        const rect = node.getBoundingClientRect();
        return { width: Math.round(rect.width), height: Math.round(rect.height) };
      }),
    );
    for (const box of boxes) {
      expect(box.width).toBeGreaterThanOrEqual(24);
      expect(box.height).toBeGreaterThanOrEqual(24);
    }
  });
});

test.describe("chat rendering", () => {
  test("registered code languages highlight and unknown languages stay readable", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await mockApi(page);
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(String(error)));
    await page.goto(`/chat/${SESSION}`, { waitUntil: "domcontentloaded" });
    await page.locator(".md-code-block").first().waitFor({ state: "visible" });

    const blocks = page.locator(".md-code-block");
    await expect(blocks).toHaveCount(2);
    await expect(blocks.nth(0).locator(".token").first()).toBeVisible();
    await expect(page.locator(".katex").first()).toBeVisible();
    await expect(blocks.nth(1)).toContainText("++[>++<-]");
    expect(errors).toEqual([]);
  });

  test("external images wait for consent; local images still load", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await mockApi(page, { localImage: true });
    const externalRequests: string[] = [];
    await page.route("https://cdn.example.test/**", (route) => {
      externalRequests.push(route.request().url());
      return route.fulfill({
        status: 200,
        contentType: "image/png",
        body: Buffer.from(
          "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
          "base64",
        ),
      });
    });
    await page.goto(`/chat/${SESSION}`, { waitUntil: "domcontentloaded" });
    await page.locator(".md-renderer").first().waitFor({ state: "visible" });
    await page.waitForTimeout(400);

    expect(externalRequests).toHaveLength(0);
    const consent = page.getByRole("button", { name: /Load Image/i });
    await expect(consent).toBeVisible();
    await consent.click();

    await expect(page.locator(`img[src="${EXTERNAL_IMAGE}"]`)).toBeVisible();
    await expect(page.locator(`img[src="${EXTERNAL_IMAGE}"]`)).toHaveAttribute(
      "referrerpolicy",
      "no-referrer",
    );
    expect(externalRequests).toHaveLength(1);
    await expect(
      page.locator('img[src="/brand/black-logo.png"]').first(),
    ).toHaveAttribute("loading", "lazy");
  });
});

test.describe("chat mobile", () => {
  test("the suggestion wraps and the wordmark requests a phone-sized image", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await mockApi(page);
    await page.goto("/chat", { waitUntil: "domcontentloaded" });
    const advice = page.locator(".dt-starter-advice-text");
    await expect(advice).toContainText("Practice eigenvalues with a small matrix");
    const layout = await advice.evaluate((node) => {
      const style = getComputedStyle(node);
      return {
        whiteSpace: style.whiteSpace,
        fits: node.scrollWidth <= node.clientWidth + 1,
      };
    });
    expect(layout.whiteSpace).toBe("normal");
    expect(layout.fits).toBe(true);

    const wordmark = page.locator('img[src*="color-word"]').first();
    await expect(wordmark).toHaveAttribute("sizes", "120px");
  });
});
