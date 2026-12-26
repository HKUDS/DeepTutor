import { expect, test, type Page } from "@playwright/test";
import { sourceModuleInventory } from "./fixtures/modules";

const SESSION = "quiz-render-audit";
const TURN = "generated-quiz-turn";
const LONG_CODE =
  "workspaceResourceConfigurationLookupForCurrentProjectWithoutFallbackOrImplicitGlobalWorkspaceSelection";
const WIDE_MATH = String.raw`\frac{a+b+c+d+e+f+g+h+i+j+k+l+m+n}{x+y+z}+p+q+r+s+t+u+v+w`;
const question = {
  question_id: "q_1",
  question: "Which choice demonstrates the requested representation?",
  question_type: "choice",
  options: {
    A: String.raw`Short formula: $\lim_{x\to0}\frac{\sin x}{x}=1$.`,
    B: "A longer explanation with natural spaces and 中文混合文本，which should wrap across multiple lines without changing the option layout.",
    C: `Long formula: $${WIDE_MATH}$.`,
    D: `Long identifier: \`${LONG_CODE}\``,
    E: `Display equation:\n\n$$${WIDE_MATH}$$`,
  },
  correct_answer: "A",
  explanation: "The short formula is correct.",
};

async function openGeneratedQuiz(page: Page) {
  const now = 1798243200;
  const common = {
    session_id: SESSION,
    capability: "deep_question",
    events: [],
    attachments: [],
    metadata: {},
    created_at: now,
  };
  const session = {
    id: SESSION,
    session_id: SESSION,
    title: "Generated quiz layout audit",
    status: "idle",
    created_at: now,
    updated_at: now,
    preferences: { capability: "chat", language: "en" },
    active_turns: [],
    leaf_message_id: 2,
    selected_leaf_message_id: 2,
    message_count: 2,
    messages: [
      { ...common, id: 1, role: "user", content: "Generate a practice question.", parent_message_id: null },
      {
        ...common, id: 2, role: "assistant", content: "", parent_message_id: 1,
        events: [
          {
            type: "result", source: "deep_question", turn_id: TURN,
            metadata: { summary: { results: [{ qa_pair: question }] } },
          },
        ],
      },
    ],
  };
  const upserts: unknown[] = [];
  await page.addInitScript(() => {
    localStorage.setItem("deeptutor.ui-layout", "modern");
    localStorage.setItem("deeptutor-language", "en");
    localStorage.setItem("deeptutor-theme", "light");
  });
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const json = (payload: unknown) => route.fulfill({ json: payload });
    if (path === "/api/modules") return json(sourceModuleInventory);
    if (path === "/api/auth/status")
      return json({ enabled: false, authenticated: true, is_admin: true });
    if (path === `/api/sessions/${SESSION}`) return json(session);
    if (path === "/api/sessions") return json({ sessions: [session] });
    if (path === "/api/settings/page-customization")
      return json({ chat: { hidden_modes: [], controls: {}, starters: {} }, learning: { hidden_features: [] } });
    if (path === "/api/settings" || path === "/api/settings/ui")
      return json({ ui: { theme: "light", language: "en", response_language: "en" }, providers: { llm: [] }, catalog: { version: 1, connections: [], services: {} } });
    if (path === "/api/settings/llm-options") return json({ options: [], active: null });
    if (path === `/api/sessions/${SESSION}/quiz-results`) return json({});
    if (path === "/api/question-notebook/entries/lookup/by-question")
      return route.fulfill({ status: 204 });
    if (path === "/api/question-notebook/entries/upsert") {
      const body = route.request().postDataJSON();
      upserts.push(body);
      return json({ ...body, id: 1, bookmarked: false });
    }
    if (path === "/api/question-notebook/categories") return json([]);
    if (path === "/api/task-board")
      return json({ cards: [], session_links: [], colors: {}, revision: 0 });
    if (path.includes("workspaces")) return json({ workspaces: [], active_workspace_id: "" });
    if (path.includes("organization")) return json({ workspace_id: "", folder_id: null, tags: [], pinned: false });
    if (path.includes("capabilities")) return json({ capabilities: [] });
    if (path.includes("tools")) return json({ tools: [] });
    if (path.includes("knowledge")) return json({ knowledge_bases: [] });
    if (path.includes("folders")) return json({ folders: [] });
    if (path.includes("tags")) return json({ tags: [] });
    if (path.includes("partners") || path.includes("personas")) return json([]);
    if (path.includes("activities")) return json({ activities: [] });
    if (path.includes("learning-index")) return json({ sources: {}, failed: [] });
    if (path.includes("settings")) return json({});
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto(`/chat/${SESSION}`, { waitUntil: "domcontentloaded" });
  return upserts;
}

for (const width of [1280, 390, 320]) {
  test(`generated quiz choices remain readable and selectable at ${width}px`, async ({ page }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: 900 });
    const upserts = await openGeneratedQuiz(page);
    const quiz = page.locator('[data-chat-grow="quiz"]');
    const short = quiz.getByRole("button", { name: /Short formula/ });
    const prose = quiz.getByRole("button", { name: /A longer explanation/ });
    const math = quiz.getByRole("button", { name: /Long formula/ });
    const code = quiz.getByRole("button", { name: /Long identifier/ });
    const display = quiz.getByRole("button", { name: /Display equation/ });
    const check = quiz.getByRole("button", { name: "Check Answer" });
    await expect(quiz.locator(".katex")).toHaveCount(3, { timeout: 45_000 });
    await expect(code.locator("code")).toHaveText(LONG_CODE);
    await expect(check).toBeDisabled();
    await page.evaluate(() => document.fonts.ready);
    await quiz.screenshot({ path: test.info().outputPath(`quiz-${width}.png`), animations: "disabled" });

    for (const choice of [short, prose, math, code, display]) {
      const widths = await choice.evaluate((node) => ({
        content: node.scrollWidth,
        available: node.clientWidth,
      }));
      expect.soft(widths.content, "choice content must not protrude beyond its row").toBeLessThanOrEqual(widths.available + 1);
    }
    // A long identifier should wrap, not require horizontal scrolling.
    const codeFits = await code.locator("code").evaluate((node) => {
      const row = node.closest("button")!.getBoundingClientRect();
      return Array.from(node.getClientRects()).every((rect) => rect.right <= row.right + 1 && rect.left >= row.left - 1);
    });
    expect.soft(codeFits).toBe(true);

    // Intrinsically wide KaTeX content must stay readable via its own local
    // scroll container without moving the whole quiz or its option label.
    for (const formula of [math, display]) {
      const fitsOrScrolls = await formula.locator(".katex-html").evaluate((node) => {
        const row = node.closest("button")!;
        const rowRect = row.getBoundingClientRect();
        const initial = node.getBoundingClientRect();
        if (initial.right <= rowRect.right + 1 && initial.left >= rowRect.left - 1) return true;
        let container = node.parentElement;
        while (container && container !== row) {
          const overflow = getComputedStyle(container).overflowX;
          if (["auto", "scroll"].includes(overflow) && container.scrollWidth > container.clientWidth) {
            container.scrollLeft = container.scrollWidth;
            const end = node.getBoundingClientRect();
            const bounds = container.getBoundingClientRect();
            return container.scrollLeft > 0 && end.right <= bounds.right + 1 && bounds.right <= rowRect.right + 1;
          }
          container = container.parentElement;
        }
        return false;
      });
      expect.soft(fitsOrScrolls, "wide equation end must be reachable through local scrolling").toBe(true);
    }

    if (width === 320) {
      await math.screenshot({ path: test.info().outputPath("quiz-320-math-scrolled.png"), animations: "disabled" });
    }

    // Keep the normal answer flow intact, including keyboard selection and
    // the original, unmodified option strings sent to the notebook API.
    await short.focus();
    await short.press("Enter");
    await expect(check).toBeEnabled();
    await check.click();
    await expect(quiz.getByText("Correct", { exact: true })).toBeVisible();
    await expect(short).toBeDisabled();
    await expect.poll(() => upserts).toContainEqual(expect.objectContaining({
      question_id: question.question_id,
      user_answer: "A",
      options: question.options,
      is_correct: true,
    }));
  });
}
