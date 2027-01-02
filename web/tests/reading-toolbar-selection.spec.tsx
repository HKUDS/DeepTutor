import {
  act,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";

initI18n("en");

const api = vi.hoisted(() => ({
  runReadingExtension: vi.fn(
    async (
      _materialId: string,
      _extensionId: string,
      _actionId: string,
      _body: { locator: number; selection: string; locale: string },
    ) => ({
      type: "card",
      title: "Translation",
      message: "",
      payload: { translation: "斜率" },
    }),
  ),
  listReadingExtensions: vi.fn(async () => [
    {
      id: "translation",
      version: "1.0.0",
      name: "Translation",
      actions: [
        {
          id: "translate_zh",
          label: "Translate to Chinese",
          requires: ["selection"],
        },
      ],
      result_types: ["card"],
    },
  ]),
}));

/** The document view is stubbed down to "report this selection upward". */
const view = vi.hoisted(() => ({
  select: null as null | ((payload: unknown) => void),
  locate: null as null | ((locator: number) => void),
  progress: null as null | ((percentage: number | null) => void),
}));

vi.mock("@/lib/reading-api", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  ...api,
  fetchExport: vi.fn(),
  getMaterial: vi.fn(async () => null),
  getReadingPosition: vi.fn(async () => ({ locator: 1, source_anchor: "" })),
  saveReadingPosition: vi.fn(),
}));

vi.mock("@/components/reading/PdfDocumentView", () => ({
  PdfDocumentView: ({
    onSelection,
  }: {
    onSelection: (payload: unknown) => void;
  }) => {
    view.select = onSelection;
    return <div data-testid="doc" />;
  },
}));

// The workspace provider asks who the learner is; an adult reader is the
// case under test, so there is no learner policy to find.
vi.mock("@/lib/auth", () => ({
  fetchAuthStatus: vi.fn(async () => null),
}));

vi.mock("@/components/reading/EpubDocumentView", () => ({
  EpubDocumentView: ({ onVisibleLocatorChange, onProgressChange }: {
    onVisibleLocatorChange: (locator: number) => void;
    onProgressChange: (percentage: number | null) => void;
  }) => {
    view.locate = onVisibleLocatorChange;
    view.progress = onProgressChange;
    return <div data-testid="epub" />;
  },
}));

vi.mock("@/components/reading/TextUnitView", () => ({
  TextUnitView: () => null,
  unitLabel: () => "page",
}));

vi.mock("@/components/reading/AnnotationList", () => ({
  AnnotationList: () => null,
}));

const material = {
  material_id: "m1",
  title: "Understanding Deep Learning",
  filename: "udl.pdf",
  unit: "page",
  mime: "application/pdf",
  render_mode: "raw",
  has_raw_view: true,
  unit_count: 10,
  unit_refs: [{ locator: 1, title: "Opening" }, { locator: 2, title: "Final chapter" }],
};

const marks = vi.hoisted(() => ({ saveMark: vi.fn(), savePdfHighlights: vi.fn(), setError: vi.fn() }));

vi.mock("@/context/ReadingContext", () => ({
  useReading: () => ({
    material,
    annotations: [],
    loading: false,
    error: "",
    openMaterial: vi.fn(),
    closeMaterial: vi.fn(),
    saveMark: marks.saveMark,
    savePdfHighlights: marks.savePdfHighlights,
    removeMark: vi.fn(),
    mergeMark: vi.fn(),
    dismissError: vi.fn(),
    setError: marks.setError,
    reportViewport: vi.fn(),
  }),
}));

const { READER_ASK_EVENT, ReaderPane } = await import(
  "@/components/reading/ReaderPane"
);
const { ReadingActionsProvider } = await import(
  "@/components/reading/ReadingActionsProvider"
);

describe("reading toolbar with a live selection", () => {
  beforeEach(() => {
    api.runReadingExtension.mockClear();
    view.select = null;
  });

  /**
   * The regression. `AnnotationPopover` dismisses itself on a document-level,
   * CAPTURE-phase pointerdown, and that used to clear the reader's selection.
   * Pressing a toolbar button therefore disabled it between `pointerdown` and
   * `click` — and a disabled control receives neither — so 翻译成中文 and the
   * three other selection-gated actions did nothing at all, silently.
   */
  it("runs a selection-gated action when the button is pressed", async () => {
    const user = userEvent.setup();
    render(<ReaderPane onClose={() => undefined} />);

    await waitFor(() => expect(view.select).not.toBeNull());
    act(() =>
      view.select?.({
        locator: 4,
        quote: "the slope of the line",
        rects: [],
        anchor: { x: 100, y: 200 },
      }),
    );

    const button = await screen.findByRole("button", {
      name: "Translate to Chinese",
    });
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);

    await waitFor(() => expect(api.runReadingExtension).toHaveBeenCalled());
    const call = api.runReadingExtension.mock.calls[0];
    expect(call).toBeDefined();
    const [materialId, extensionId, actionId, body] = call;
    expect(materialId).toBe("m1");
    expect(extensionId).toBe("translation");
    expect(actionId).toBe("translate_zh");
    expect(body.selection).toBe("the slope of the line");
    // The selection's own unit, not the scroll-derived viewport locator: the
    // server verifies the quote against the text of the unit it is told about
    // and 400s when they disagree.
    expect(body.locator).toBe(4);
  });

  it("uses one batch for two page-local highlights and no single-row write", async () => {
    const user = userEvent.setup();
    render(<ReaderPane onClose={() => undefined} />);
    await waitFor(() => expect(view.select).not.toBeNull());
    const rects = [[0.1, 0.2, 0.3, 0.4]];
    const pdfHighlights = [
      { annotation_id: "first", locator: 1, quote: "ALPHA", rects },
      { annotation_id: "second", locator: 2, quote: "BRAVO", rects },
    ];
    act(() => view.select?.({
      locator: 1, quote: "ALPHA BRAVO", rects, pdfHighlights,
      anchor: { x: 100, y: 200 },
    }));
    const popover = await screen.findByRole("dialog", { name: "Annotate selection" });
    await user.click(within(popover).getByRole("button", { name: "Highlight" }));
    expect(marks.savePdfHighlights).toHaveBeenCalledTimes(1);
    expect(marks.savePdfHighlights).toHaveBeenCalledWith(
      pdfHighlights.map(part => ({ ...part, color: "yellow" })),
    );
    expect(marks.saveMark).not.toHaveBeenCalled();
  });

  it("does not write a partial selection or a multi-page citation, but asking still carries the quote", async () => {
    const user = userEvent.setup();
    render(<ReaderPane onClose={() => undefined} />);
    await waitFor(() => expect(view.select).not.toBeNull());
    const rects = [[0.1, 0.2, 0.3, 0.4]];
    act(() => view.select?.({
      locator: 1, quote: "ALPHA BRAVO", rects, pdfHighlights: [],
      anchor: { x: 100, y: 200 },
    }));
    const popover = await screen.findByRole("dialog", { name: "Annotate selection" });
    await user.click(within(popover).getByRole("button", { name: "Highlight" }));
    await user.click(within(popover).getByRole("button", { name: "Save citation" }));
    expect(marks.savePdfHighlights).not.toHaveBeenCalled();
    expect(marks.saveMark).not.toHaveBeenCalled();
    expect(marks.setError).toHaveBeenCalledWith("Select text on one PDF page for this action.");
    const asks: unknown[] = [];
    const onAsk = (event: Event) => asks.push((event as CustomEvent).detail);
    window.addEventListener(READER_ASK_EVENT, onAsk);
    try {
      await user.click(within(popover).getByRole("button", { name: "Ask about this" }));
      expect(asks).toEqual([expect.objectContaining({ quote: "ALPHA BRAVO", locator: 1 })]);
    } finally {
      window.removeEventListener(READER_ASK_EVENT, onAsk);
    }
  });

  it("keeps secondary reading tools behind the more menu", async () => {
    const user = userEvent.setup();
    render(
      <ReaderPane
        onClose={() => undefined}
        onToggleBookmark={() => undefined}
      />,
    );

    const more = await screen.findByRole("button", { name: "More" });
    // At every width now, not only on phones: history, auto-jump and export
    // are settings and once-a-session actions, not toolbar buttons.
    expect(more.className).not.toContain("md:hidden");
    expect(
      screen.queryByRole("button", { name: /Export annotated file/ }),
    ).not.toBeInTheDocument();
    expect(more).toHaveAttribute("aria-haspopup", "menu");
    expect(
      screen.getByRole("button", { name: /Bookmark this page/ }),
    ).toBeVisible();

    await user.click(more);
    const menu = screen.getByRole("menu", { name: "More" });
    const autoJump = within(menu).getByRole("menuitemcheckbox", {
      name: /Auto-jump on/,
    });
    expect(autoJump.getAttribute("aria-checked")).toBe("true");
    expect(autoJump).toHaveFocus();

    await user.click(autoJump);
    expect(
      within(menu).getByRole("menuitemcheckbox", { name: /Auto-jump off/ }),
    ).toHaveAttribute("aria-checked", "false");

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu", { name: "More" })).not.toBeInTheDocument();
    expect(more).toHaveFocus();
  });

  /**
   * Inside a workspace the selection's verbs are on the popover, and they
   * are messages in the reading conversation: the popover hands the passage
   * and the words to the workspace instead of running an extension with its
   * own model call and its own result card.
   */
  it("sends selection actions to the reading conversation", async () => {
    const user = userEvent.setup();
    const asks: Array<Record<string, unknown>> = [];
    const onAsk = (event: Event) =>
      asks.push((event as CustomEvent<Record<string, unknown>>).detail);
    window.addEventListener(READER_ASK_EVENT, onAsk);
    render(
      <ReadingActionsProvider materialId="m1" locator={1}>
        <ReaderPane onClose={() => undefined} />
      </ReadingActionsProvider>,
    );

    await waitFor(() => expect(view.select).not.toBeNull());
    act(() =>
      view.select?.({
        locator: 4,
        quote: "the slope of the 3 line",
        // What the page view recovers once the margin line number is gone.
        text: "the slope of the line",
        rects: [],
        anchor: { x: 100, y: 200 },
      }),
    );

    const popover = await screen.findByRole("dialog", {
      name: "Annotate selection",
    });
    const translate = await within(popover).findByRole("button", {
      name: "Translate this passage into Chinese",
    });
    expect(translate).toHaveTextContent("Translate");
    expect(
      within(popover).getByRole("button", { name: "Ask about this" }),
    ).toBeVisible();
    // The extension the prompt replaced is not offered a second time.
    expect(
      within(popover).queryByRole("button", { name: "Translate to Chinese" }),
    ).not.toBeInTheDocument();
    await user.click(translate);

    window.removeEventListener(READER_ASK_EVENT, onAsk);
    expect(asks).toEqual([
      expect.objectContaining({
        quote: "the slope of the line",
        locator: 4,
        prompt: "Translate this passage into Chinese",
      }),
    ]);
    expect(api.runReadingExtension).not.toHaveBeenCalled();
    // The popover closes once the question is on its way.
    expect(
      screen.queryByRole("dialog", { name: "Annotate selection" }),
    ).not.toBeInTheDocument();
  });
});

it("shows real EPUB progress inside the final chapter rather than declaring completion (#1673)", async () => {
  material.render_mode = "epub";
  material.unit_count = 2;
  try {
    render(<ReaderPane onClose={() => undefined} />);
    await waitFor(() => expect(view.locate).not.toBeNull());
    act(() => view.locate?.(2));
    expect(screen.getByText("Final chapter")).toBeVisible();
    expect(screen.queryByText("· 100%")).not.toBeInTheDocument();
    act(() => view.progress?.(0.62));
    expect(screen.getByText("· 62%")).toBeVisible();
    act(() => view.progress?.(0.73));
    expect(screen.getByText("· 73%")).toBeVisible();
    act(() => view.progress?.(1));
    expect(screen.getByText("· 100%")).toBeVisible();
  } finally {
    material.render_mode = "raw";
    material.unit_count = 10;
  }
});
