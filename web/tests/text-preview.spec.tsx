import React from "react";
import { render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import TextPreview from "@/components/chat/preview/previewers/TextPreview";
import { apiFetch } from "@/lib/api";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/lib/api", () => ({ apiFetch: vi.fn() }));
vi.mock("next/dynamic", () => ({
  default: () => ({ lang }: { lang: string }) => <div data-testid="code-block">{lang}</div>,
}));

const serve = (text: string) => vi.mocked(apiFetch).mockResolvedValue(new Response(text));
beforeEach(() => vi.clearAllMocks());

it("shows plain text in the app theme's colors, wrapped and with its lines intact", async () => {
  const text = `第一行\n\n  indented\n${"x".repeat(5000)}`;
  serve(text);
  render(<TextPreview url="/notes.txt" filename="notes.txt" />);
  const pre = await screen.findByTestId("plain-text-preview");
  expect(pre.textContent).toBe(text);
  expect(pre).toHaveClass("text-[var(--foreground)]", "bg-[var(--card)]", "whitespace-pre-wrap");
  expect(pre).not.toHaveAttribute("style");
  expect(screen.queryByTestId("code-block")).toBeNull();
});

it("announces that a file is still loading until its text arrives", async () => {
  let respond: (response: Response) => void = () => {};
  vi.mocked(apiFetch).mockReturnValue(
    new Promise((resolve) => {
      respond = resolve;
    }),
  );
  render(<TextPreview url="/notes.txt" filename="notes.txt" />);
  const status = screen.getByRole("status");
  expect(status).toHaveTextContent("Loading preview…");
  expect(status).toHaveClass("text-[var(--foreground)]");
  respond(new Response("ready"));
  expect(await screen.findByTestId("plain-text-preview")).toHaveTextContent("ready");
  expect(screen.queryByRole("status")).toBeNull();
});

it("keeps delimited rows unbroken and scrollable by keyboard", async () => {
  serve("a,b\n1,2");
  render(<TextPreview url="/data.csv" filename="data.csv" />);
  const pre = await screen.findByTestId("plain-text-preview");
  expect(pre).toHaveClass("overflow-x-auto", "whitespace-pre");
  expect(pre).toHaveAttribute("tabindex", "0");
});

it("still highlights source code with the chosen code theme", async () => {
  serve("print(1)");
  render(<TextPreview url="/main.py" filename="main.py" />);
  expect(await screen.findByTestId("code-block")).toHaveTextContent("python");
  expect(screen.queryByTestId("plain-text-preview")).toBeNull();
});
