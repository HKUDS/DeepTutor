import { sourceModuleInventory } from "./fixtures/modules";
import { emptyLearningIndex } from "./fixtures/learning-index";
import { expect, test, type Page } from "@playwright/test";

const BASE_URL =
  process.env.WEB_BASE_URL ||
  process.env.NEXT_PUBLIC_API_BASE ||
  "http://localhost:3000";

function json(data: unknown) {
  return {
    status: 200,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(data),
  };
}

async function openBook(page: Page, interactiveHtml?: string) {
  const paragraph = (chapter: number, section: number) =>
    Array.from(
      { length: 12 },
      (_, row) =>
        `Chapter ${chapter}, section ${section}, row ${row + 1}: ${"deterministic browser reading content. ".repeat(16)}`,
    ).join("\n\n");

  const block = (pageId: string, section: number) => ({
    id: `${pageId}-block-${section}`,
    type: "text",
    status: "ready",
    title: `Section ${section}`,
    params: {},
    payload: { body: paragraph(Number(pageId.slice(-1)), section) },
    source_anchors: [],
    metadata: {},
    error: "",
    created_at: 1,
    updated_at: 1,
  });

  const summary = (id: string, title: string, order: number) => ({
    id,
    book_id: "sequential-fixture",
    chapter_id: `${id}-chapter`,
    title,
    learning_objectives: [],
    content_type: "theory",
    status: "ready",
    order,
    blocks: [],
    block_count: 3,
    links: [],
    parent_page_id: "",
    error: "",
    created_at: 1,
    updated_at: 1,
  });

  const summaries = [
    summary("page-1", "Previous chapter", 1),
    summary("page-2", "Current long chapter", 2),
    summary("page-3", "Next chapter", 3),
  ];
  const fullPage = (base: (typeof summaries)[number]) => ({
    ...base,
    blocks: [1, 2, 3].map((section) => {
      const text = block(base.id, section);
      if (!interactiveHtml || section !== 1) return text;
      return {
        ...text,
        type: "interactive",
        payload: { code: { language: "html", content: interactiveHtml } },
      };
    }),
  });
  const book = {
    id: "sequential-fixture",
    title: "Sequential reading fixture ".repeat(6).trim(),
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
    book_id: "sequential-fixture",
    current_page_id: "page-2",
    visited_page_ids: ["page-2"],
    bookmarked_page_ids: [],
    quiz_attempts: [],
    weak_chapters: [],
    score: 0,
    updated_at: 1,
  };

  await page.route("**/api/**", async (route) => {
    const requestUrl = new URL(route.request().url());
    // Middleware proxies same-origin API calls to the backend. Point the
    // browser fixture directly at that destination so Next's proxy cannot
    // rewrite it away from Playwright's mock.
    const url =
      requestUrl.origin === "http://127.0.0.1:8001"
        ? new URL(requestUrl.pathname + requestUrl.search, BASE_URL)
        : requestUrl;
    const { pathname } = url;
    if (pathname === "/api/modules") return route.fulfill({ json: sourceModuleInventory });
    if (pathname === "/api/dashboard/learning-index") {
      return route.fulfill(json(emptyLearningIndex));
    }
    if (pathname === "/api/books/sequential-fixture/pages/page-1") {
      return route.fulfill(json({ page: fullPage(summaries[0]) }));
    }
    if (pathname === "/api/books/sequential-fixture/pages/page-2") {
      return route.fulfill(json({ page: fullPage(summaries[1]) }));
    }
    if (pathname === "/api/books/sequential-fixture/pages/page-3") {
      return route.fulfill(json({ page: fullPage(summaries[2]) }));
    }
    if (pathname === "/api/books/sequential-fixture") {
      return route.fulfill(
        json({ book, spine: null, pages: summaries, progress }),
      );
    }
    if (pathname === "/api/books") {
      return route.fulfill(json({ books: [{ ...book, reading: null }] }));
    }
    if (pathname === "/api/settings") {
      return route.fulfill(json({ catalog: [] }));
    }
    if (pathname.endsWith("/learning-captures")) {
      return route.fulfill(json({ captures: [] }));
    }
    if (pathname.endsWith("/progress/visit")) {
      return route.fulfill(json({ progress }));
    }
    return route.fulfill(json({}));
  });

  await page.goto(`${BASE_URL}/books/sequential-fixture/pages/page-2`, {
    waitUntil: "domcontentloaded",
  });
  return book;
}

test("book arrows read the current chapter before turning chapters", async ({
  page,
}) => {
  const book = await openBook(page);
  // A hidden reader (for example when the mobile chapter sidebar is expanded)
  // must not turn the page and skip unread content.
  await page.keyboard.press("ArrowRight");
  await expect(page).toHaveURL(/\/pages\/page-2(?:[?#]|$)/);

  await page.getByRole("button", { name: "Collapse chapters" }).click();
  await expect(
    page.getByRole("heading", { name: "Current long chapter" }),
  ).toBeVisible();
  await expect(page.getByText("Chapter 2, section 3, row 12:")).toBeVisible();

  const reader = page.getByTestId("chapter-scroll-container");
  await expect(reader).toBeVisible();
  const firstScreen = await reader.evaluate((element) => ({
    clientHeight: element.clientHeight,
    maxScrollTop: element.scrollHeight - element.clientHeight,
    scrollTop: element.scrollTop,
  }));
  expect(firstScreen.maxScrollTop).toBeGreaterThan(firstScreen.clientHeight);

  await page.keyboard.press("ArrowRight");
  const afterRight = await reader.evaluate((element) => ({
    maxScrollTop: element.scrollHeight - element.clientHeight,
    scrollTop: element.scrollTop,
  }));
  expect(afterRight.scrollTop).toBeGreaterThan(0);
  expect(afterRight.scrollTop).toBeLessThan(afterRight.maxScrollTop);
  await expect(
    page.getByRole("heading", { name: "Current long chapter" }),
  ).toBeVisible();
  await expect
    .poll(() =>
      page
        .getByTestId("chapter-progress")
        .evaluate((element) => (element as HTMLProgressElement).value),
    )
    .toBe(Math.round((afterRight.scrollTop / afterRight.maxScrollTop) * 100));

  await reader.evaluate((element) => {
    element.scrollTop = element.scrollHeight;
  });
  await expect
    .poll(() =>
      page
        .getByTestId("chapter-progress")
        .evaluate((element) => (element as HTMLProgressElement).value),
    )
    .toBe(100);
  await page.keyboard.press("ArrowRight");
  await expect(page).toHaveURL(/\/pages\/page-3(?:[?#]|$)/);
  await expect(
    page.getByRole("heading", { name: "Next chapter" }),
  ).toBeVisible();
  await expect(await reader.evaluate((element) => element.scrollTop)).toBe(0);

  await page.keyboard.press("ArrowLeft");
  await expect(page).toHaveURL(/\/pages\/page-2(?:[?#]|$)/);
  await expect(
    page.getByRole("heading", { name: "Current long chapter" }),
  ).toBeVisible();
  await expect
    .poll(() =>
      reader.evaluate(
        (element) =>
          element.scrollTop === element.scrollHeight - element.clientHeight,
      ),
    )
    .toBe(true);

  await page.keyboard.press("ArrowLeft");
  const afterLeft = await reader.evaluate((element) => ({
    maxScrollTop: element.scrollHeight - element.clientHeight,
    scrollTop: element.scrollTop,
  }));
  expect(afterLeft.scrollTop).toBeGreaterThan(0);
  expect(afterLeft.scrollTop).toBeLessThan(afterLeft.maxScrollTop);
  await expect(
    page.getByRole("heading", { name: "Current long chapter" }),
  ).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator(".dt-crumb.is-instance").filter({ hasText: book.title })).toBeInViewport();
  expect(await reader.evaluate(element => element.scrollHeight > element.clientHeight)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("HTML quiz grades locally in both Visualize previews", async ({ page, context }) => {
  await openBook(page, `<!doctype html><html><head>
    <meta name="viewport" content="width=device-width"></head><body>
    <label>2 + 2 <input id="answer"></label>
    <button type="button" id="check">Check answer</button>
    <button type="button" id="reset">Reset</button>
    <output id="feedback"></output>
    <script>
      const input = document.getElementById("answer");
      const result = document.getElementById("feedback");
      document.getElementById("check").onclick = () => {
        result.textContent = !input.value.trim() ? "Required" :
          input.value === "4" ? "Correct" : "Incorrect";
      };
      document.getElementById("reset").onclick = () => {
        input.value = "";
        result.textContent = "Ready";
      };
      result.textContent = "Ready";
    </script></body></html>`);
  await page.getByRole("button", { name: "Collapse chapters" }).click();

  async function grade(view: Page) {
    const iframe = view.locator(
      view === page ? 'iframe[title="HTML visualization"]' : "iframe",
    );
    await expect(iframe).toHaveAttribute("sandbox", "allow-scripts");
    const frame = iframe.contentFrame();
    const answer = frame.getByRole("textbox");
    const check = frame.getByRole("button", { name: "Check answer" });
    const feedback = frame.locator("output");
    await expect(feedback).toHaveText("Ready");
    await check.click();
    await expect(feedback).toHaveText("Required");
    await answer.fill("5");
    await check.click();
    await expect(feedback).toHaveText("Incorrect");
    await answer.fill("4");
    await check.press("Enter");
    await expect(feedback).toHaveText("Correct");
    await answer.fill("3");
    await check.click();
    await expect(feedback).toHaveText("Incorrect");
    await frame.getByRole("button", { name: "Reset" }).click();
    await expect(answer).toHaveValue("");
    await expect(feedback).toHaveText("Ready");
  }

  await grade(page);
  const popup = context.waitForEvent("page");
  await page.getByRole("button", { name: "Open in new tab" }).click();
  await grade(await popup);
});
