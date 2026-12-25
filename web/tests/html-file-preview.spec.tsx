import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import HtmlPreview from "@/components/chat/preview/previewers/HtmlPreview";

const fixture = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/lib/api", () => ({ apiFetch: fixture.apiFetch }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("next/dynamic", () => ({
  default: () =>
    function RichCodeBlockStub({ raw }: { raw: string }) {
      return <pre data-testid="html-source">{raw}</pre>;
    },
}));

// The minimal acceptance sample from #3604.
const LESSON = [
  "<!doctype html>",
  '<button id="check">Check answer</button>',
  '<output id="result"></output>',
  "<script>",
  '  document.getElementById("check").onclick = () => {',
  '    document.getElementById("result").textContent = "Correct!";',
  "  };",
  "</script>",
].join("\n");

function textResponse(text: string): Response {
  return {
    ok: true,
    headers: { get: () => null },
    text: async () => text,
  } as unknown as Response;
}

beforeEach(() => {
  fixture.apiFetch.mockReset();
  fixture.apiFetch.mockResolvedValue(textResponse(LESSON));
});

it("renders statically by default and only runs scripts after opt-in", async () => {
  render(<HtmlPreview url="/files/lesson.html" filename="lesson.html" />);

  const frame = await screen.findByTitle("lesson.html");
  // Static default: an empty sandbox runs no scripts at all.
  expect(frame.getAttribute("sandbox")).toBe("");
  expect(frame.getAttribute("srcdoc")).toContain("Check answer");
  expect(frame.getAttribute("srcdoc")).toContain(
    "Content-Security-Policy",
  );

  fireEvent.click(screen.getByRole("button", { name: "Interactive preview" }));

  const interactive = await screen.findByTitle("lesson.html");
  // Opaque origin: scripts may run, same-origin access may not.
  expect(interactive.getAttribute("sandbox")).toBe("allow-scripts");
  expect(interactive.getAttribute("sandbox")).not.toContain(
    "allow-same-origin",
  );
  expect(interactive.getAttribute("srcdoc")).toContain('textContent = "Correct!"');
});

it("offers the source view alongside the preview", async () => {
  render(<HtmlPreview url="/files/lesson.html" filename="lesson.html" />);
  await screen.findByTitle("lesson.html");

  fireEvent.click(screen.getByRole("button", { name: "View source" }));

  expect(screen.getByTestId("html-source").textContent).toContain(
    "Check answer",
  );
  expect(screen.queryByTitle("lesson.html")).toBeNull();
});

it("does not carry the script opt-in over to another file", async () => {
  const { rerender } = render(
    <HtmlPreview url="/files/lesson.html" filename="lesson.html" />,
  );
  await screen.findByTitle("lesson.html");
  fireEvent.click(screen.getByRole("button", { name: "Interactive preview" }));
  expect(
    (await screen.findByTitle("lesson.html")).getAttribute("sandbox"),
  ).toBe("allow-scripts");

  fixture.apiFetch.mockResolvedValue(textResponse("<p>other</p>"));
  rerender(<HtmlPreview url="/files/other.html" filename="other.html" />);

  const frame = await screen.findByTitle("other.html");
  expect(frame.getAttribute("sandbox")).toBe("");
});
