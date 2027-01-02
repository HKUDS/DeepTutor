import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import { FindInDocumentBar } from "@/components/reading/FindInDocumentBar";

beforeEach(() => {
  initI18n("en");
});

describe("FindInDocumentBar", () => {
  it("disables navigation while there are no results", () => {
    render(
      <FindInDocumentBar
        query=""
        onQueryChange={() => undefined}
        resultCount={0}
        activeResult={0}
        onPrevious={() => undefined}
        onNext={() => undefined}
        onClose={() => undefined}
      />,
    );

    expect(screen.getByRole("button", { name: "Previous match" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Next match" })).toBeDisabled();
  });

  it("reports query changes and closes on Escape", () => {
    const onQueryChange = vi.fn();
    const onClose = vi.fn();
    render(
      <FindInDocumentBar
        query="rank"
        onQueryChange={onQueryChange}
        resultCount={2}
        activeResult={1}
        onPrevious={() => undefined}
        onNext={() => undefined}
        onClose={onClose}
      />,
    );

    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: "rank of a matrix" },
    });
    expect(onQueryChange).toHaveBeenCalledWith("rank of a matrix");

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("moves between results with Enter and Shift+Enter while focused", () => {
    const onNext = vi.fn();
    const onPrevious = vi.fn();
    render(
      <FindInDocumentBar
        query="rank"
        onQueryChange={() => undefined}
        resultCount={3}
        activeResult={0}
        onPrevious={onPrevious}
        onNext={onNext}
        onClose={() => undefined}
      />,
    );

    const input = screen.getByRole("searchbox");
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });

    expect(onNext).toHaveBeenCalledTimes(1);
    expect(onPrevious).toHaveBeenCalledTimes(1);
  });
});
