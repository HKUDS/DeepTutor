import { expect, test, type Locator, type Page } from "@playwright/test";
import { sourceModuleInventory } from "./fixtures/modules";
import { emptyLearningIndex } from "./fixtures/learning-index";
import { emptyTaskBoard } from "./fixtures/task-board";

const SESSION = "ask-footer";
const TURN = "turn-ask-footer";
const LABELS = {
  en: { previous: "Previous question", skip: "Skip", terminalSkip: "Skip and submit", next: "Next", nextDescription: "Next question", submit: "Submit", submitDescription: "Submit answers" },
  de: { previous: "Vorherige Frage", skip: "Überspringen", terminalSkip: "Überspringen und absenden", next: "Weiter", nextDescription: "Nächste Frage", submit: "Absenden", submitDescription: "Antworten absenden" },
};
type Locale = keyof typeof LABELS;

async function openConversation(page: Page, language: Locale) {
  const timestamp = Math.floor(Date.now() / 1000);
  const askUser = {
    intro: "Before we begin, pick your preferences.",
    questions: [
      { id: "approach", header: "Approach", prompt: "Which approach?", options: ["Example", "Derivation"].map(label => ({ label, description: null })), multi_select: false, allow_free_text: true, placeholder: null },
      { id: "aids", header: "Study aids", prompt: "Which study aids?", options: ["Worked example", "Practice question", "Summary"].map(label => ({ label, description: null })), multi_select: true, allow_free_text: true, placeholder: null },
    ],
  };
  // Persisted tool_result envelope; the real ordinary Chat card remains waiting
  // for an answer. No model/backend data or real learner session is used.
  const event = {
    type: "tool_result", source: "chat", stage: "responding", content: "",
    session_id: SESSION, turn_id: TURN, seq: 1, timestamp,
    metadata: { tool_call_id: "call-ask-footer", tool_metadata: { ask_user: askUser } },
  };
  const session = {
    id: SESSION, session_id: SESSION, title: "Ordinary Chat choices",
    status: "waiting_input", active_turns: [{ id: TURN, turn_id: TURN }],
    created_at: timestamp, updated_at: timestamp,
    preferences: { capability: "chat", language: "en", workspace_mode: "" },
    leaf_message_id: 2, selected_leaf_message_id: 2,
    messages: [
      { id: 1, session_id: SESSION, role: "user", content: "Help me study.", capability: "chat", events: [], attachments: [], metadata: {}, created_at: timestamp, parent_message_id: null },
      { id: 2, session_id: SESSION, role: "assistant", content: "Let's choose your study preferences.", capability: "chat", events: [event], attachments: [], metadata: {}, trace: { turn_id: TURN, total: 1, last_seq: 1 }, created_at: timestamp, parent_message_id: 1 },
    ],
  };
  await page.addInitScript(language => {
    localStorage.setItem("deeptutor.ui-layout", "modern");
    localStorage.setItem("deeptutor-language", language);
    localStorage.setItem("deeptutor-theme", "light");
    localStorage.setItem("deeptutor.modelgo_sidebar_promo_dismissed_v1", "1");
  }, language);
  await page.routeWebSocket(/\/ws(?:[/?]|$)/, socket => socket.onMessage(() => {}));
  await page.route("**/api/**", route => {
    const path = new URL(route.request().url()).pathname;
    const json = (data: unknown) => route.fulfill({ json: data });
    if (path === "/api/modules") return json(sourceModuleInventory);
    if (path === "/api/auth/status") return json({ enabled: false, authenticated: true, role: "admin", is_admin: true });
    if (path === "/api/settings" || path === "/api/settings/ui") {
      return json({ ui: { theme: "light", language, response_language: "en" }, providers: { llm: [] }, catalog: { version: 1, connections: [], services: {} } });
    }
    if (path === "/api/settings/page-customization") return json({ chat: { hidden_modes: [], controls: { skills: true, mcp: true, partners: true, preferences: true, voice: true }, starters: {} }, learning: { hidden_features: [] } });
    if (path === "/api/settings/llm-options") return json({ options: [], active: null });
    if (path === "/api/capabilities/registered") return json({ capabilities: ["chat", "ask_questions"] });
    if (path === `/api/sessions/${SESSION}`) return json(session);
    if (path === "/api/sessions") return json({ sessions: [{ ...session, messages: undefined, message_count: 2 }] });
    if (path === "/api/dashboard/learning-index") return json(emptyLearningIndex);
    if (path === "/api/task-board") return json(emptyTaskBoard);
    if (path.endsWith("/stream") || path === "/api/task-board/events") return route.fulfill({ status: 200, contentType: "text/event-stream", body: ": fixture idle\n\n" });
    if (path.includes("organization")) return json({ workspace_id: "", folder_id: null, tags: [], pinned: false });
    if (path.includes("partners") || path.includes("partner-groups") || path.includes("personas")) return json([]);
    if (path.includes("tools")) return json({ tools: [] });
    if (path.includes("knowledge")) return json({ knowledge_bases: [] });
    if (path.includes("folders")) return json({ folders: [] });
    if (path.includes("tags")) return json({ tags: [] });
    if (path.includes("workspaces") || path.includes("registrations")) return json({ workspaces: [], active_workspace_id: "" });
    if (path.includes("threads")) return json({ threads: [] });
    return json({});
  });
  await page.goto(`/chat/${SESSION}`, { waitUntil: "domcontentloaded" });
  const firstOption = page.locator('[data-chat-message-id="2"] button[aria-pressed]').first();
  await expect(firstOption).toBeVisible({ timeout: 90_000 });
  return firstOption.locator('xpath=ancestor::div[contains(@class,"rounded-xl") and contains(@class,"border")][1]');
}

async function assertFooter(card: Locator, controls: Locator[], singleRow: boolean) {
  const cardBounds = (await card.boundingBox())!;
  const bounds = await Promise.all(controls.map(async control => {
    await expect(control).toBeEnabled();
    return (await control.boundingBox())!;
  }));
  for (const box of bounds) {
    expect(box.height).toBeGreaterThanOrEqual(39);
    expect(box.x).toBeGreaterThanOrEqual(cardBounds.x);
    expect(box.x + box.width).toBeLessThanOrEqual(cardBounds.x + cardBounds.width + 1);
  }
  for (let i = 0; i < bounds.length; i++) {
    for (let j = i + 1; j < bounds.length; j++) {
      const a = bounds[i], b = bounds[j];
      const overlapX = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
      const overlapY = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
      expect(Math.min(overlapX, overlapY), `footer buttons ${i} and ${j} overlap`).toBeLessThanOrEqual(0);
    }
  }
  if (singleRow) {
    const centers = bounds.map(box => box.y + box.height / 2);
    expect(Math.max(...centers) - Math.min(...centers)).toBeLessThanOrEqual(1);
  }
  for (const control of controls) {
    expect(await control.evaluate(element => {
      const box = element.getBoundingClientRect();
      return [box.left + 2, box.left + box.width / 2, box.right - 2]
        .every(x => element.contains(document.elementFromPoint(x, box.y + box.height / 2)));
    })).toBe(true);
  }
}

for (const [width, language] of [[280, "en"], [320, "en"], [390, "en"], [810, "en"], [1440, "en"], [320, "de"]] as const) {
  test(`ordinary Chat ask-user footer at ${width}px (${language})`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: width < 400 ? 760 : 900 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    const card = await openConversation(page, language);
    const labels = LABELS[language];
    const action = (name: string) => card.getByRole("button", { name, exact: true });
    await expect(action(labels.previous)).toHaveCount(0);
    if (language === "en") await expect(card.getByText("Unanswered questions will be submitted as skipped.")).toBeVisible();
    const firstSkip = action(labels.skip);
    const firstNext = action(labels.next);
    await expect(firstNext).toHaveAccessibleDescription(labels.nextDescription);
    await firstSkip.scrollIntoViewIfNeeded();
    await page.evaluate(() => document.fonts.ready);
    const singleRow = width >= 320 && language === "en";
    const firstBounds = await Promise.all([firstSkip.boundingBox(), firstNext.boundingBox()]);
    await assertFooter(card, [firstSkip, firstNext], singleRow);
    await firstSkip.click(); // skips the first question and advances
    const worked = card.getByRole("button", { name: /Worked example/ });
    await expect(worked).toBeVisible();
    await worked.click();
    await expect(worked).toHaveAttribute("aria-pressed", "true");
    const previous = action(labels.previous);
    const skip = action(labels.terminalSkip);
    const submit = action(labels.submit);
    await expect(submit).toHaveAccessibleDescription(labels.submitDescription);
    await previous.scrollIntoViewIfNeeded();
    await page.evaluate(() => document.fonts.ready);
    // Hide only Next's development badge in comparison screenshots.
    await page.addStyleTag({ content: "nextjs-portal { display: none !important; }" });
    if (width <= 390 && width >= 320 && language === "en") {
      await page.screenshot({ path: testInfo.outputPath("footer.png"), animations: "disabled" });
    }
    await assertFooter(card, [previous, skip, submit], singleRow);
    expect(await previous.innerText()).toBe(""); // icon-only with full accessible name
    const lastBounds = await Promise.all([skip.boundingBox(), submit.boundingBox()]);
    for (let i = 0; i < firstBounds.length; i++) {
      expect(Math.abs(firstBounds[i]!.x - lastBounds[i]!.x)).toBeLessThanOrEqual(1);
      expect(Math.abs(firstBounds[i]!.width - lastBounds[i]!.width)).toBeLessThanOrEqual(1);
    }
    if (!singleRow) {
      const backBounds = (await previous.boundingBox())!;
      const skipBounds = lastBounds[0]!;
      const submitBounds = lastBounds[1]!;
      // The previous/skip group remains together; primary intentionally
      // occupies the whole next row when translated labels don't fit.
      expect(Math.abs(backBounds.y + backBounds.height / 2 - (skipBounds.y + skipBounds.height / 2))).toBeLessThanOrEqual(1);
      expect(submitBounds.y).toBeGreaterThanOrEqual(Math.max(backBounds.y + backBounds.height, skipBounds.y + skipBounds.height));
      const row = (await submit.locator("..").boundingBox())!;
      expect(Math.abs(row.x - submitBounds.x)).toBeLessThanOrEqual(1);
      expect(Math.abs(row.width - submitBounds.width)).toBeLessThanOrEqual(1);
    }
    await previous.focus();
    await expect(previous).toBeFocused();
    await previous.press("Enter");
    await expect(card.getByText("Which approach?", { exact: true })).toBeVisible();
    // Later answers are already present, so the earlier tab's Skip also
    // transparently says that it submits the card now.
    await expect(action(labels.terminalSkip)).toBeVisible();
    await action(labels.next).press("Enter");
    await expect(worked).toHaveAttribute("aria-pressed", "true");
  });
}
