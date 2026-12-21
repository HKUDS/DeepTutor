import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import BookGroundingPanel from "@/app/(workspace)/learning/books/components/BookGroundingPanel";
import SectionBlock from "@/app/(workspace)/learning/books/components/blocks/SectionBlock";
import type { Block } from "@/lib/book-types";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: (input: RequestInfo | URL, init?: RequestInit) => fetch(input, init),
}));

function block(payload: Record<string, unknown>): Block {
  return { id: "blk-1", type: "section", payload } as unknown as Block;
}

afterEach(() => vi.unstubAllGlobals());

describe("grounded section citations", () => {
  it("renders source heading, p.N chips and teaching extensions", () => {
    const { container } = render(
      <SectionBlock
        knowledgeBases={["kb:test"]}
        block={block({
          subsections: [
            {
              heading: "Attention",
              body: "A query is compared with every key [p.10].",
              source_heading: "How Self-Attention Works",
              citations: [
                { page: 10, quote: "A query is compared with every key." },
              ],
              extensions: ["教学延伸：像查目录一样。"],
            },
          ],
        })}
      />,
    );
    expect(container.textContent).toContain("How Self-Attention Works");
    expect(container.textContent).toContain("教学延伸：像查目录一样。");
    expect(screen.getByRole("button", { name: /p\.10$/ })).toBeTruthy();
  });

  it("opens the quotes + source page dialog when a p.N chip is clicked", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => ({
      ok: true,
      json: async () => ({ files: [{ name: "book.pdf" }] }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    render(
      <SectionBlock
        knowledgeBases={["kb:test"]}
        block={block({
          subsections: [
            {
              heading: "Attention",
              body: "Body [p.10].",
              citations: [
                { page: 10, quote: "A query is compared with every key." },
              ],
            },
          ],
        })}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /p\.10$/ }));
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    expect(screen.getByRole("dialog").textContent).toContain(
      "A query is compared with every key.",
    );
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some((call) =>
          String(call[0]).includes("/api/knowledge-bases/kb%3Atest/files"),
        ),
      ).toBe(true),
    );
    await waitFor(() => {
      const image = screen.getByRole("img", { name: "Source page p.10" });
      expect(image.getAttribute("src")).toContain("/api/knowledge-bases/kb%3Atest/source-page");
      expect(image.getAttribute("src")).toContain("page=10");
    });
  });
});

describe("grounding report panel", () => {
  it("loads the report after opening and renders chapter checks", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => ({
      ok: true,
      json: async () => ({
        totals: { chapters: 1, citations: 94, citation_errors: 0, gate_coverage: 1 },
        chapters: [
          {
            order: 2,
            title: "2. Large Language Models",
            page_id: "pg-2",
            citations: 94,
            citation_errors: 0,
            anchors_out_of_range: [],
            covered: "11/12",
            mention_coverage: "12/12",
            gate_coverage: 1,
            gate_missing_sections: [],
          },
        ],
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    render(<BookGroundingPanel bookId="bk:1" pageId="pg-2" />);
    fireEvent.click(screen.getByRole("button"));
    await waitFor(() => expect(screen.getByText(/Quote-verified citations: 94/)).toBeTruthy());
    expect(screen.getByText(/Source-section coverage: 11\/12/)).toBeTruthy();
    expect(screen.queryByText("Loading grounding report…")).toBeNull();
  });
});
