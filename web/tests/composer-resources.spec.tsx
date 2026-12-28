import { useRef, useState, type ReactNode } from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Wand2 } from "lucide-react";
import ComposerResources from "@/components/chat/home/ComposerResources";
import { TrayList, TrayOption, TraySearch } from "@/components/chat/home/ComposerTrayMenu";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
function Harness({ list }: { list?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  return (
    <>
      <button>Outside</button>
      <ComposerResources
        open={open}
        onOpenChange={setOpen}
        onBack={() => {}}
        triggerRef={triggerRef}
        panelRef={panelRef}
        items={[
          { key: "books", label: "Books", group: "learning", icon: Wand2, count: 0, onPick: () => {} },
          {
            key: "skills",
            label: "Skills",
            group: "apps",
            icon: Wand2,
            count: picked ? 1 : 0,
            summary: "Workspace default",
            node: list ?? (
              <button onClick={() => setPicked(!picked)} aria-pressed={picked}>
                Tutor
              </button>
            ),
          },
        ]}
      />
    </>
  );
}
const trigger = () => screen.getByRole("button", { name: /Resources/ });
const card = () => screen.getByRole("dialog", { name: "Resources" });
const rows = () => within(card()).getAllByRole("button").map((row) => row.textContent);

it("shows one level: tools by name, and one row for each place", () => {
  render(<Harness />);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  fireEvent.click(trigger());
  expect(card()).toHaveFocus();
  expect(rows()).toEqual(["SkillsWorkspace default", "navigation.learning"]);
  fireEvent.click(screen.getByRole("button", { name: "navigation.learning" }));
  expect(rows()).toEqual(["navigation.learning", "Books"]);
});

it("keeps a selection through Back and reopening, in the one card", async () => {
  render(<Harness />);
  fireEvent.click(trigger());
  fireEvent.click(screen.getByRole("button", { name: /Skills/ }));
  fireEvent.click(screen.getByRole("button", { name: "Tutor" }));
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  fireEvent.keyDown(screen.getByRole("button", { name: "Tutor" }), { key: "Escape" });
  expect(screen.getByRole("button", { name: "Skills1" })).toHaveAttribute("aria-pressed", "true");
  fireEvent.keyDown(card(), { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(trigger()).toHaveFocus();
  fireEvent.click(trigger());
  expect(rows()).toEqual(["Skills1", "navigation.learning"]);
});

it("walks its rows from the keyboard, in and back out", () => {
  render(<Harness />);
  fireEvent.click(trigger());
  fireEvent.keyDown(card(), { key: "ArrowUp" });
  fireEvent.keyDown(card(), { key: "ArrowRight" });
  expect(rows()).toEqual(["navigation.learning", "Books"]);
  fireEvent.keyDown(card(), { key: "ArrowLeft" });
  expect(rows()).toEqual(["Skills1", "navigation.learning"].map((row) => row.replace("1", "Workspace default")));
});

it.each([
  ["isComposing", { isComposing: true }],
  ["key code 229", { keyCode: 229 }],
])("leaves a list's search to an open input method (%s)", (_, composing) => {
  render(
    <Harness
      list={
        <>
          <TraySearch value="zhong" onChange={() => {}} placeholder="Search" />
          <TrayList label="Skills">
            <TrayOption title="Zhong" selected={false} leading={null} onSelect={() => {}} />
          </TrayList>
        </>
      }
    />,
  );
  fireEvent.click(trigger());
  fireEvent.click(screen.getByRole("button", { name: /Skills/ }));
  const search = screen.getByRole("searchbox", { name: "Search" });
  expect(search).toHaveFocus();
  for (const key of ["ArrowDown", "ArrowUp", "Enter", "Escape"]) {
    expect(fireEvent.keyDown(search, { key, ...composing })).toBe(true);
    // Still in the list, not back at the first level.
    expect(search).toBeInTheDocument();
    expect(search).toHaveFocus();
  }
  fireEvent.keyDown(search, { key: "ArrowDown" });
  expect(screen.getByRole("option", { name: "Zhong" })).toHaveFocus();
  fireEvent.keyDown(search, { key: "Escape" });
  expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
  expect(card()).toBeInTheDocument();
});

it("closes on an outside click", async () => {
  render(<Harness />);
  fireEvent.click(trigger());
  fireEvent.mouseDown(screen.getByRole("button", { name: "Outside" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

it.each([
  ["above", window.innerHeight - 55],
  ["below", 80],
])("hangs %s a trigger, outside the composer's container query", (side, top) => {
  // Issue #2053: the composer surface is `container-type: inline-size`, which
  // Firefox uses as the containing block of a position:fixed descendant.
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(80, top, 72, 32));
  const { container } = render(<div style={{ containerType: "inline-size" }}><Harness /></div>);
  fireEvent.click(trigger());
  const { style } = card();
  expect(container.contains(card())).toBe(false);
  expect(style.left).toBe("80px");
  expect(style.top).toBe(side === "below" ? `${top + 32 + 6}px` : "auto");
  expect(style.bottom).toBe(side === "above" ? `${window.innerHeight - top + 6}px` : "auto");
  const anchor = [style.top, style.bottom, style.left];
  fireEvent.click(screen.getByRole("button", { name: /Skills/ }));
  expect([style.top, style.bottom, style.left]).toEqual(anchor);
});
