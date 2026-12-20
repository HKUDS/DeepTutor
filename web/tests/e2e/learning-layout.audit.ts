import { sourceModuleInventory } from "./fixtures/modules";
import { emptyLearningIndex } from "./fixtures/learning-index";
import { emptyTaskBoard } from "./fixtures/task-board";
import { expect, test, type Page } from "@playwright/test";

/**
 * Layout contracts for the two learning surfaces whose chrome changes with
 * the viewport: the book reader (chapter rail) and mastery study (mode switch
 * and path outline). The reading PDF chrome is covered beside its zoom tests.
 *
 * The drawing and focus assertions are the point: a 390px reader must not be
 * squeezed by a 220px inline rail, and both sheets must return focus to the
 * control that opened them.
 */

const BOOK_ID = "sequential-fixture";
const MASTERY_ID = "reading-perf";
const MASTERY_SESSION = "mastery-perf-session";

const paragraph = (chapter: number) =>
  Array.from(
    { length: 8 },
    (_, row) =>
      `Chapter ${chapter}, row ${row + 1}: ${"deterministic reading content. ".repeat(6)}`,
  ).join("\n\n");

const bookPage = (id: string, title: string, order: number, chapter: number) => ({
  id,
  book_id: BOOK_ID,
  chapter_id: `${id}-chapter`,
  title,
  learning_objectives: [],
  content_type: "theory",
  status: "ready",
  order,
  blocks: [
    {
      id: `${id}-block-1`,
      type: "text",
      status: "ready",
      title: "Reading",
      params: {},
      payload: { body: paragraph(chapter) },
      source_anchors: [],
      metadata: {},
      error: "",
      created_at: 1,
      updated_at: 1,
    },
  ],
  block_count: 1,
  links: [],
  parent_page_id: "",
  error: "",
  created_at: 1,
  updated_at: 1,
});

const summaries = [
  bookPage("page-1", "Previous chapter", 1, 1),
  bookPage("page-2", "Current long chapter", 2, 2),
  bookPage("page-3", "Next chapter", 3, 3),
];

const book = {
  id: BOOK_ID,
  revision: 1,
  title: "Sequential reading fixture",
  description: "",
  status: "ready",
  proposal: null,
  knowledge_bases: [],
  language: "en",
  page_count: 3,
  chapter_count: 3,
  created_at: 1,
  updated_at: 1,
  metadata: {},
};

const progress = {
  book_id: BOOK_ID,
  current_page_id: "page-2",
  visited_page_ids: ["page-2"],
  bookmarked_page_ids: [],
  quiz_attempts: [],
  weak_chapters: [],
  score: 0,
  updated_at: 1,
};

const masteryTopic = {
  path_id: MASTERY_ID,
  name: "Neuroplasticity Foundations",
  metadata: {
    path_id: MASTERY_ID,
    goal: "Understand how learning changes the brain",
    description: "",
    emoji: "🧠",
    map_seed: 7,
    status: "active",
    created_at: 1,
    updated_at: 2,
  },
  sources: [],
  path_revision: 3,
  next: {
    action: "teach",
    knowledge_point_id: "kp-2",
    knowledge_point_name: "Long-term potentiation",
    knowledge_point_type: "concept",
    status: "learning",
    gate: "",
    mastery: 0.35,
    threshold: 0.8,
    reason: "",
    forgetting_risk: 0.1,
    pending_prompt: "",
    session_id: MASTERY_SESSION,
  },
  map: {
    name: "Neuroplasticity Foundations",
    counts: { mastered: 1, learning: 1, new: 1, total: 3 },
    due_reviews: 0,
    complete: false,
    modules: [
      {
        id: "mod-1",
        name: "Neurons and signals",
        objective: "Explain how a neuron carries a signal.",
        order: 0,
        mastered: 1,
        total: 3,
        knowledge_points: [
          {
            id: "kp-1",
            name: "Action potential",
            type: "concept",
            prerequisite_ids: [],
            topic_source_ids: [],
            status: "mastered",
            mastery: 0.92,
            mastery_source: "system",
            override_note: "",
          },
          {
            id: "kp-2",
            name: "Long-term potentiation",
            type: "concept",
            prerequisite_ids: ["kp-1"],
            topic_source_ids: [],
            status: "learning",
            mastery: 0.35,
            mastery_source: "system",
            override_note: "",
          },
          {
            id: "kp-3",
            name: "Synaptic pruning",
            type: "concept",
            prerequisite_ids: ["kp-1"],
            topic_source_ids: [],
            status: "new",
            mastery: 0,
            mastery_source: "",
            override_note: "",
          },
        ],
      },
    ],
  },
  reviews: [],
  learner_profile: null,
  session_count: 1,
  updated_at: 2,
};

const masteryMessages = [
  {
    id: 1,
    session_id: MASTERY_SESSION,
    role: "assistant",
    content:
      "## Long-term potentiation\n\nWhen two neurons fire together repeatedly, the connection between them strengthens.\n\n> Quick check: why does re-reading feel productive but leave little trace?",
    capability: "mastery_path",
    events: [],
    attachments: [],
    metadata: {},
    created_at: 1,
    parent_message_id: null,
  },
];

async function installFixtures(page: Page) {
  await page.routeWebSocket("**/ws/**", (socket) => {
    socket.onMessage((message) => {
      let parsed: Record<string, unknown> = {};
      try {
        parsed = JSON.parse(String(message)) as Record<string, unknown>;
      } catch {
        return;
      }
      if (parsed.type !== "subscribe") return;
      socket.send(
        JSON.stringify({
          type: "subscribed",
          book_id: parsed.book_id,
          path_id: parsed.path_id,
          revision: 0,
          latest_seq: 0,
          events: [],
        }),
      );
    });
  });

  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const json = (payload: unknown) => route.fulfill({ json: payload });
    if (path === "/api/modules") return json(sourceModuleInventory);
    if (path === "/api/auth/status")
      return json({ enabled: false, authenticated: true });
    if (path === "/api/settings/ui")
      return json({ theme: "system", language: "en", response_language: "en" });
    if (path === "/api/settings/display")
      return json({ content_font_scale: 100, content_line_spacing: "normal" });
    if (path === "/api/settings") return json({ catalog: [] });
    if (path === "/api/settings/page-customization")
      return json({
        chat: {
          hidden_modes: [],
          controls: {
            skills: true,
            mcp: true,
            partners: true,
            preferences: true,
            voice: true,
          },
          starters: {},
        },
        learning: { hidden_features: [] },
      });
    if (path === "/api/settings/workspace/registrations")
      return json({ workspaces: [] });
    if (path === "/api/settings/llm-options")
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
    if (path === "/api/dashboard/learning-index")
      return json(emptyLearningIndex);
    if (path === "/api/dashboard/suggestions")
      return json({ suggestions: [], stale: false });
    if (path === "/api/task-board") return json(emptyTaskBoard);
    if (path === "/api/task-board/events" || path === "/api/calendar/events" || path === "/api/calendar/stream") {
      return route.fulfill({
        status: 200,
        headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
        body: ": test\n\n",
      });
    }
    if (path === "/api/partners" || path === "/api/partner-groups")
      return json([]);
    if (path === "/api/partners/navigation") return json({ partners: [] });
    if (path === "/api/workspaces") return json({ workspaces: [] });
    if (path === "/api/sessions") return json({ sessions: [] });
    if (path === "/api/capabilities/registered")
      return json({ capabilities: [] });
    if (path === "/api/mastery-paths/topics/index")
      return json({ topics: [] });
    if (path === "/api/reading/workspaces/index")
      return json({ workspaces: [] });
    if (path === "/api/space/mcp/servers") return json({ servers: [] });
    if (path === "/api/settings/chat-attachments") return json({});
    if (path === "/api/knowledge-bases/list")
      return json({ knowledge_bases: [] });
    if (path === "/api/subagents/settings" || path === "/api/subagents/connections")
      return json({});
    if (path === "/api/tools") return json({ tools: [] });
    if (path === "/api/dashboard/learning-library/books")
      return json({ books: [] });

    if (path === `/api/books/${BOOK_ID}`)
      return json({ book, spine: null, pages: summaries, progress });
    if (path.startsWith(`/api/books/${BOOK_ID}/pages/`)) {
      const id = path.split("/").pop();
      return json({
        page: summaries.find((candidate) => candidate.id === id) ?? summaries[0],
      });
    }
    if (path === `/api/books/${BOOK_ID}/health`)
      return json({ status: "ready", issues: [] });
    if (path.endsWith("/learning-captures")) return json({ captures: [] });
    if (path.endsWith("/progress/visit")) return json({ progress });

    if (path === "/api/mastery-paths/review-strategies")
      return json({ strategies: [] });
    if (path === `/api/mastery-paths/topics/${MASTERY_ID}`)
      return json(masteryTopic);
    if (path === `/api/mastery-paths/topics/${MASTERY_ID}/sessions`)
      return json({
        path_id: MASTERY_ID,
        sessions: [
          {
            session_id: MASTERY_SESSION,
            title: "Long-term potentiation",
            created_at: 1,
            updated_at: 2,
            status: "idle",
            active_turn_id: "",
            message_count: 1,
            last_message: "Quick check",
            pinned: false,
            archived: false,
            has_pending_question: false,
          },
        ],
      });
    if (path === `/api/mastery-paths/topics/${MASTERY_ID}/ask-hint`)
      return json({ hint: "" });
    if (path.startsWith(`/api/mastery-paths/progress/${MASTERY_ID}/events`))
      return json([]);
    if (path === `/api/mastery-paths/progress/${MASTERY_ID}`) return json({});
    if (path === `/api/sessions/${MASTERY_SESSION}`)
      return json({
        id: MASTERY_SESSION,
        session_id: MASTERY_SESSION,
        title: "Long-term potentiation",
        created_at: 1,
        updated_at: 2,
        status: "idle",
        preferences: {
          capability: "mastery_path",
          workspace_mode: "mastery",
          mastery_path_id: MASTERY_ID,
        },
        active_turns: [],
        messages: masteryMessages,
      });
    return json({});
  });
}

function boxesOverlap(
  a: { x: number; y: number; width: number; height: number },
  b: { x: number; y: number; width: number; height: number },
) {
  return !(
    a.x + a.width <= b.x ||
    b.x + b.width <= a.x ||
    a.y + a.height <= b.y ||
    b.y + b.height <= a.y
  );
}

test.describe("book reader layout", () => {
  for (const width of [390, 820, 1440]) {
    test(`keeps the chapter chrome out of the reading column at ${width}px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await installFixtures(page);
      await page.goto(`/learning/books/${BOOK_ID}/pages/page-2`, {
        waitUntil: "domcontentloaded",
      });
      await expect(
        page.getByRole("heading", { name: "Current long chapter" }),
      ).toBeVisible();

      const article = await page.locator("article").boundingBox();
      expect(article?.width ?? 0).toBeGreaterThan(width < 1024 ? (width < 768 ? 280 : 450) : 650);

      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth,
      );
      expect(overflow).toBeLessThanOrEqual(1);

      const title = await page.locator("header h1").boundingBox();
      const badge = await page.locator("header span.rounded-full").first().boundingBox();
      if (title && badge) expect(boxesOverlap(title, badge)).toBe(false);

      const trigger = page.getByRole("button", { name: "Chapters", exact: true });
      if (width < 1024) {
        await expect(trigger).toBeVisible();
        await expect(page.locator('aside[aria-label="Chapters"]')).not.toBeVisible();
      } else {
        await expect(trigger).not.toBeVisible();
        await expect(page.locator('aside[aria-label="Chapters"]')).toBeVisible();
      }

      const next = page.locator("footer").getByRole("button", { name: "Next chapter" });
      if (await next.count()) {
        const footerBox = await next.boundingBox();
        const chat = await page.getByRole("button", { name: "Chat" }).boundingBox();
        if (footerBox && chat) expect(boxesOverlap(footerBox, chat)).toBe(false);
      }
    });
  }

  test("chapter drawer traps focus, closes on Escape, and restores the trigger", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await installFixtures(page);
    await page.goto(`/learning/books/${BOOK_ID}/pages/page-2`, {
      waitUntil: "domcontentloaded",
    });
    const trigger = page.getByRole("button", { name: "Chapters", exact: true });
    await trigger.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: "Chapters" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Close" })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(trigger).toBeFocused();
  });

  test("drawer does not animate when reduced motion is requested", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await installFixtures(page);
    await page.goto(`/learning/books/${BOOK_ID}/pages/page-2`, {
      waitUntil: "domcontentloaded",
    });
    await page.getByRole("button", { name: "Chapters", exact: true }).click();
    const duration = await page
      .getByRole("dialog", { name: "Chapters" })
      .evaluate((element) => getComputedStyle(element).transitionDuration);
    expect(Number.parseFloat(duration)).toBeLessThanOrEqual(0.001);
  });
});

test("long mastery goals leave the profile and first session readable", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await installFixtures(page);
  await page.route(
    (url) => url.pathname === `/api/mastery-paths/topics/${MASTERY_ID}`,
    (route) => route.fulfill({
      json: {
        ...masteryTopic,
        metadata: {
          ...masteryTopic.metadata,
          goal: "Explain how repeated practice changes synaptic strength. ".repeat(30),
        },
        learner_profile: {
          prior_knowledge: "Basic neuroscience",
          target_level: "Explain long-term potentiation",
          time_budget: "One hour per week",
          preferences: "Use worked examples",
          notes: "",
        },
      },
    }),
  );
  await page.goto(`/learning/mastery/${MASTERY_ID}`, { waitUntil: "domcontentloaded" });

  await expect(page.getByText("Basic neuroscience")).toBeInViewport({ ratio: 0.99 });
  await expect(
    page.locator("aside").getByRole("button", { name: /Long-term potentiation/ }),
  ).toBeInViewport({ ratio: 0.99 });
});

test.describe("mastery study layout", () => {
  for (const width of [390, 820, 1440]) {
    test(`keeps modes and progress reachable at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await installFixtures(page);
      await page.goto(
        `/learning/mastery/${MASTERY_ID}/sessions/${MASTERY_SESSION}`,
        { waitUntil: "domcontentloaded" },
      );
      await expect(
        page.getByRole("heading", { name: "Neuroplasticity Foundations" }).first(),
      ).toBeVisible();

      const review = page.getByRole("button", { name: "Review", exact: true });
      await expect(review).toBeVisible();
      const reviewBox = await review.boundingBox();
      expect((reviewBox?.x ?? 0) + (reviewBox?.width ?? 0)).toBeLessThanOrEqual(
        width + 1,
      );

      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth,
      );
      expect(overflow).toBeLessThanOrEqual(1);
      expect(await page.locator("main").count()).toBe(1);

      const outline = page.getByRole("button", { name: "Show outline", exact: true });
      if (width < 1280) {
        await expect(outline).toBeVisible();
      } else {
        await expect(outline).not.toBeVisible();
      }
    });
  }

  test("outline sheet closes on Escape and restores the trigger", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await installFixtures(page);
    await page.goto(
      `/learning/mastery/${MASTERY_ID}/sessions/${MASTERY_SESSION}`,
      { waitUntil: "domcontentloaded" },
    );
    const trigger = page.getByRole("button", { name: "Show outline", exact: true });
    await trigger.click();
    const dialog = page.getByRole("dialog", { name: "Outline" });
    await expect(dialog).toBeVisible();
    await expect(
      dialog.getByRole("button", { name: "Hide outline" }),
    ).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(trigger).toBeFocused();
  });
});
