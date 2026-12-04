import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { NotebookCategory } from "@/lib/notebook-api";
import BankScopeRail from "@/components/space/question-bank/BankScopeRail";
import {
  barTags,
  matchTags,
  movePin,
  togglePin,
} from "@/components/coco/bank/pinLogic";
import TagPicker from "@/components/coco/bank/TagPicker";
import PinActions from "@/components/coco/bank/PinActions";

const tag = (id: number, name: string, entry_count = 1): NotebookCategory =>
  ({ id, name, entry_count }) as NotebookCategory;

const TAGS = [
  tag(1, "Q03数形结合", 12),
  tag(2, "Q10相遇问题II", 12),
  tag(3, "错题"),
];

describe("pin helpers", () => {
  it("bar shows pinned tags in pin order, skipping unknown ids", () => {
    expect(barTags(TAGS, [3, 99, 1], null).map((c) => c.id)).toEqual([3, 1]);
  });

  it("bar also shows the tag being viewed when it is not pinned", () => {
    expect(barTags(TAGS, [3], 2).map((c) => c.id)).toEqual([3, 2]);
    expect(barTags(TAGS, [3], 3).map((c) => c.id)).toEqual([3]);
  });

  it("toggles and moves pins without touching the input", () => {
    const pinned = [1, 2];
    expect(togglePin(pinned, 3)).toEqual([1, 2, 3]);
    expect(togglePin(pinned, 1)).toEqual([2]);
    expect(movePin(pinned, 2, -1)).toEqual([2, 1]);
    expect(movePin(pinned, 1, -1)).toEqual([1, 2]);
    expect(movePin(pinned, 2, 1)).toEqual([1, 2]);
    expect(pinned).toEqual([1, 2]);
  });

  it("matches tag names case-insensitively", () => {
    expect(matchTags(TAGS, " q10 ").map((c) => c.id)).toEqual([2]);
    expect(matchTags(TAGS, "").length).toBe(3);
  });
});

describe("tag bar", () => {
  const stats = {
    total: 30,
    wrong: 0,
    unresolved: 0,
    bookmarked: 0,
    uncategorized: 0,
  } as never;

  it("shows only the tags it is given as pinned", () => {
    render(
      <BankScopeRail
        scope={{ kind: "all" }}
        stats={stats}
        categories={TAGS}
        pinnedIds={[3]}
        onSelect={() => undefined}
      />,
    );
    expect(screen.getByText("错题")).toBeTruthy();
    expect(screen.queryByText("Q03数形结合")).toBeNull();
  });

  it("shows every tag when no pins are passed (upstream behaviour)", () => {
    render(
      <BankScopeRail
        scope={{ kind: "all" }}
        stats={stats}
        categories={TAGS}
        onSelect={() => undefined}
      />,
    );
    expect(screen.getByText("Q03数形结合")).toBeTruthy();
  });
});

describe("tag picker", () => {
  it("searches, selects, and pins", () => {
    const onSelect = vi.fn();
    const onTogglePin = vi.fn();
    render(
      <TagPicker
        categories={TAGS}
        pinnedIds={[3]}
        onSelect={onSelect}
        onTogglePin={onTogglePin}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /标签/ }));
    fireEvent.change(screen.getByPlaceholderText("搜索标签…"), {
      target: { value: "Q10" },
    });
    expect(screen.queryByText("Q03数形结合")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "固定 Q10相遇问题II" }));
    expect(onTogglePin).toHaveBeenCalledWith(2);
    fireEvent.click(screen.getByText("Q10相遇问题II"));
    expect(onSelect).toHaveBeenCalledWith(2);
  });

  it("says when nothing matches", () => {
    render(
      <TagPicker
        categories={TAGS}
        pinnedIds={[]}
        onSelect={() => undefined}
        onTogglePin={() => undefined}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /标签/ }));
    fireEvent.change(screen.getByPlaceholderText("搜索标签…"), {
      target: { value: "没有这个" },
    });
    expect(screen.getByText("没有找到标签")).toBeTruthy();
  });
});

describe("pin actions in the tag manager", () => {
  it("pins an unpinned tag", () => {
    const onToggle = vi.fn();
    render(
      <PinActions
        id={2}
        name="Q10"
        pinnedIds={[1]}
        onToggle={onToggle}
        onMove={() => undefined}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "固定 Q10" }));
    expect(onToggle).toHaveBeenCalledWith(2);
    expect(screen.queryByRole("button", { name: "左移 Q10" })).toBeNull();
  });

  it("moves a pinned tag", () => {
    const onMove = vi.fn();
    render(
      <PinActions
        id={2}
        name="Q10"
        pinnedIds={[1, 2]}
        onToggle={() => undefined}
        onMove={onMove}
      />,
    );
    expect(screen.getByRole("button", { name: "取消固定 Q10" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "左移 Q10" }));
    expect(onMove).toHaveBeenCalledWith(2, -1);
    expect(
      (screen.getByRole("button", { name: "右移 Q10" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });
});
