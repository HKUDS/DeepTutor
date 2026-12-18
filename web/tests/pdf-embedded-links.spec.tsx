import { fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PdfPage } from "@/components/reading/PdfPage";
import type { PdfDocument } from "@/lib/pdfjs-loader";

vi.mock("@/lib/pdfjs-loader", () => ({
  outputScale: () => 1,
  loadPdfjs: async () => ({
    TextLayer: class {
      async render() {}
      cancel() {}
    },
  }),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(() => {
  vi.restoreAllMocks();
});

function createMockDoc(annotations: unknown[]) {
  const page3Ref = { num: 30, gen: 0 };
  const getAnnotations = vi.fn(async () => annotations);
  const page = {
    cleanup: vi.fn(),
    getAnnotations,
    getTextContent: async () => ({ items: [], styles: {} }),
    getViewport: ({ scale }: { scale: number }) => ({
      width: 600 * scale,
      height: 800 * scale,
      rotation: 0,
      scale,
      transform: [scale, 0, 0, -scale, 0, 800 * scale],
    }),
    render: () => ({
      cancel: () => undefined,
      promise: Promise.resolve(),
    }),
  };
  const doc = {
    numPages: 5,
    getPage: vi.fn(async () => page),
    getDestination: vi.fn(async (name: string) =>
      name === "conclusion" ? [page3Ref, { name: "Fit" }] : null,
    ),
    getPageIndex: vi.fn(async (ref: unknown) => (ref === page3Ref ? 2 : 0)),
  } as unknown as PdfDocument;

  return { doc, getAnnotations, page3Ref };
}

describe("PdfPage embedded hyperlink layer", () => {
  it("renders safe external links and resolves internal destination clicks", async () => {
    const onInternalLinkClick = vi.fn();
    const { doc, getAnnotations } = createMockDoc([
      {
        id: "ext-1",
        subtype: "Link",
        rect: [60, 600, 360, 640],
        url: "https://github.com/HKUDS/DeepTutor",
      },
      {
        id: "unsafe-1",
        subtype: "Link",
        rect: [60, 500, 360, 540],
        unsafeUrl: "javascript:alert(1)",
      },
      {
        id: "int-1",
        subtype: "Link",
        rect: [60, 400, 360, 440],
        dest: "conclusion",
      },
    ]);

    const view = render(
      <PdfPage
        doc={doc}
        locator={1}
        width={600}
        fallbackRatio={4 / 3}
        active
        annotations={[]}
        onInternalLinkClick={onInternalLinkClick}
      />,
    );

    await waitFor(() =>
      expect(view.container.querySelector("[data-pdf-link-layer]")).not.toBeNull(),
    );
    expect(getAnnotations).toHaveBeenCalledWith({ intent: "display" });

    const anchors = view.container.querySelectorAll<HTMLAnchorElement>(
      "[data-pdf-link-layer] a",
    );
    expect(anchors).toHaveLength(1);
    expect(anchors[0].getAttribute("href")).toBe("https://github.com/HKUDS/DeepTutor");
    expect(anchors[0].getAttribute("target")).toBe("_blank");
    expect(anchors[0].getAttribute("rel")).toBe("noopener noreferrer");
    expect(Number.parseFloat(anchors[0].style.left)).toBeCloseTo(10, 5);
    expect(Number.parseFloat(anchors[0].style.top)).toBeCloseTo(20, 5);
    expect(Number.parseFloat(anchors[0].style.width)).toBeCloseTo(50, 5);
    expect(Number.parseFloat(anchors[0].style.height)).toBeCloseTo(5, 5);

    const buttons = view.container.querySelectorAll<HTMLButtonElement>(
      "[data-pdf-link-layer] button",
    );
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]);

    await waitFor(() => expect(onInternalLinkClick).toHaveBeenCalledWith(3));
  });

  it("ignores link clicks when the reader just completed a text selection", async () => {
    const onInternalLinkClick = vi.fn();
    const { doc } = createMockDoc([
      {
        id: "int-1",
        subtype: "Link",
        rect: [60, 400, 360, 440],
        dest: "conclusion",
      },
    ]);

    vi.spyOn(window, "getSelection").mockReturnValue({
      isCollapsed: false,
      toString: () => "selected text",
    } as Selection);

    const view = render(
      <PdfPage
        doc={doc}
        locator={1}
        width={600}
        fallbackRatio={4 / 3}
        active
        annotations={[]}
        onInternalLinkClick={onInternalLinkClick}
      />,
    );

    const button = await waitFor(() => {
      const node = view.container.querySelector<HTMLButtonElement>(
        "[data-pdf-link-layer] button",
      );
      expect(node).not.toBeNull();
      return node!;
    });

    fireEvent.click(button);
    await Promise.resolve();
    expect(onInternalLinkClick).not.toHaveBeenCalled();
  });

  it("clears link elements when the page becomes inactive", async () => {
    const { doc } = createMockDoc([
      {
        id: "ext-1",
        subtype: "Link",
        rect: [60, 600, 360, 640],
        url: "https://example.com",
      },
    ]);

    const view = render(
      <PdfPage
        doc={doc}
        locator={1}
        width={600}
        fallbackRatio={4 / 3}
        active
        annotations={[]}
      />,
    );

    await waitFor(() =>
      expect(view.container.querySelector("[data-pdf-link-layer] a")).not.toBeNull(),
    );

    view.rerender(
      <PdfPage
        doc={doc}
        locator={1}
        width={600}
        fallbackRatio={4 / 3}
        active={false}
        annotations={[]}
      />,
    );
    expect(view.container.querySelector("[data-pdf-link-layer]")).toBeNull();
  });
});


it("ignores a destination resolved after the document closed", async () => {
  const { doc } = createMockDoc([{id: "old", subtype: "Link", rect: [60, 400, 360, 440], dest: "chapter"}]);
  let finish!: (dest: unknown[]) => void;
  vi.mocked(doc.getDestination).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const onNavigate = vi.fn();
  const view = render(<PdfPage doc={doc} locator={1} width={600} fallbackRatio={1} active annotations={[]} onInternalLinkClick={onNavigate} />);
  const button = await waitFor(() => {
    const element = view.container.querySelector("[data-pdf-link-layer] button");
    expect(element).not.toBeNull();
    return element!;
  });
  fireEvent.click(button);
  view.unmount();
  finish([2]);
  await Promise.resolve();
  await Promise.resolve();
  expect(onNavigate).not.toHaveBeenCalled();
});
