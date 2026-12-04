import { expect, test } from "@playwright/test";
import { emptyLearningIndex } from "./fixtures/learning-index";
import { sourceModuleInventory } from "./fixtures/modules";

test.use({
  viewport: { width: 1707, height: 1067 },
  contextOptions: { reducedMotion: "reduce" },
});

const pathId = "render-topic";
const sessionId = "render-session";
const messages = Array.from({ length: 52 }, (_, index) => {
  const user = index % 2 === 0;
  const derivation = Array.from({ length: 40 }, (_, term) =>
    `Term $\\frac{x_${term}^2+1}{n+1}$.`,
  ).join(" ");
  return {
    id: index + 1,
    session_id: sessionId,
    parent_message_id: index || null,
    role: user ? "user" : "assistant",
    capability: "mastery_path",
    content: user ? `Question ${index / 2 + 1}` : `Derivation ${(index + 1) / 2}\n\n${derivation}`,
    events: [],
    attachments: [],
    created_at: 1,
  };
});

test("a long learning transcript defers offscreen formulas without losing history or draft text", async ({ page }) => {
  await page.route("**/api/**", async (route) => {
    const pathname = new URL(route.request().url()).pathname;
    const fixtures: Record<string, unknown> = {
      "/api/auth/status": { enabled: false, authenticated: true, role: "admin", is_admin: true },
      "/api/modules": sourceModuleInventory,
      "/api/settings/ui": { language: "en" },
      "/api/settings": {
        ui: { theme: "light", language: "en", response_language: "en" },
        catalog: {
          version: 1,
          connections: [],
          services: {
            llm: { active_profile_id: null, active_model_id: null, profiles: [] },
          },
        },
      },
      "/api/dashboard/learning-index": emptyLearningIndex,
      "/api/partners": [],
      "/api/partner-groups": [],
      [`/api/mastery-paths/topics/${pathId}`]: {
        path_id: pathId,
        name: "Calculus",
        metadata: {},
        sources: [],
        next: {},
        map: { modules: [], counts: { mastered: 0, total: 1 } },
        reviews: [],
      },
      [`/api/mastery-paths/topics/${pathId}/sessions`]: { sessions: [{ session_id: sessionId }] },
      [`/api/sessions/${sessionId}`]: {
        session_id: sessionId,
        preferences: {
          capability: "mastery_path",
          workspace_mode: "mastery_path",
          mastery_path_id: pathId,
          mastery_session_mode: "study",
        },
        messages,
      },
    };
    await route.fulfill({ json: fixtures[pathname] ?? {} });
  });

  await page.goto(`/learning/mastery/${pathId}/sessions/${sessionId}`);
  const transcript = page.locator("[data-chat-scroll-root]");
  const firstReply = transcript.locator('[data-chat-message-id="2"]');
  const lastReply = transcript.locator('[data-chat-message-id="52"]');
  const firstFormula = firstReply.locator(".katex-mathml").first();
  const lastFormula = lastReply.locator(".katex-mathml").first();

  await expect(transcript.locator("[data-chat-message-id]")).toHaveCount(52);
  await expect(firstReply.locator(".katex-mathml")).toHaveCount(40, { timeout: 15_000 });
  await expect(firstReply.getByRole("article")).toBeAttached();
  await expect(lastFormula).toBeAttached();
  await expect(lastReply).toHaveCSS("content-visibility", "visible");
  const isRendered = (locator: typeof firstFormula) =>
    locator.evaluate((element) => element.checkVisibility({ contentVisibilityAuto: true }));
  await expect.poll(() => isRendered(firstFormula)).toBe(false);
  await expect.poll(() => isRendered(lastFormula)).toBe(true);

  const composer = page.locator("textarea:visible");
  await composer.pressSequentially("Could you expand this?");
  await expect(composer).toHaveValue("Could you expand this?");

  await page.getByRole("button", { name: "1. Question 1", exact: true }).press("Enter");
  await expect.poll(() => isRendered(firstFormula)).toBe(true);
  await expect(firstReply.getByRole("article")).toBeInViewport();
  await expect(firstFormula.locator("math")).toBeAttached();
  await expect(composer).toHaveValue("Could you expand this?");
});
