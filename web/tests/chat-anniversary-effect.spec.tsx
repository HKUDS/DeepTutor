import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ChatAnniversaryEffect from "@/features/chat/components/ChatAnniversaryEffect";
import {
  ANNIVERSARY_DISMISSED_STORAGE_KEY,
  ANNIVERSARY_FADE_OUT_MS,
  resetAnniversarySessionFallback,
} from "@/features/chat/model/anniversary";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));

const IN_WINDOW = new Date(2026, 11, 28, 12, 0, 0);
const BEFORE_WINDOW = new Date(2026, 11, 27, 23, 59, 59);
const AFTER_WINDOW = new Date(2027, 0, 12, 0, 0, 0);

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
  resetAnniversarySessionFallback();
  vi.useRealTimers();
});

describe("ChatAnniversaryEffect", () => {
  it("renders the backdrop, tagline, and accessible dismiss button inside the window", () => {
    const { container } = render(<ChatAnniversaryEffect now={IN_WINDOW} />);

    const backdrop = container.querySelector('[data-anniversary-backdrop="true"]');
    expect(backdrop).toBeInTheDocument();
    expect(backdrop).toHaveAttribute("aria-hidden", "true");
    expect(container.querySelectorAll(".dt-anniversary-glow")).toHaveLength(2);
    expect(container.querySelectorAll(".dt-anniversary-piece-drop")).toHaveLength(34);

    expect(
      screen.getByText("One year of DeepTutor. Thank you for learning with us."),
    ).toBeInTheDocument();

    const button = screen.getByRole("button", { name: "Hide the anniversary effect" });
    expect(button).toHaveAttribute("type", "button");
    expect(button).not.toHaveAttribute("title");
  });

  it("renders nothing outside the anniversary window", () => {
    const before = render(<ChatAnniversaryEffect now={BEFORE_WINDOW} />);
    expect(before.container.innerHTML).toBe("");
    before.unmount();

    const after = render(<ChatAnniversaryEffect now={AFTER_WINDOW} />);
    expect(after.container.innerHTML).toBe("");
  });

  it("renders nothing when the conversation already has messages", () => {
    const { container, rerender } = render(
      <ChatAnniversaryEffect hasMessages={false} now={IN_WINDOW} />,
    );
    expect(container.querySelector('[data-anniversary-backdrop="true"]')).toBeInTheDocument();

    rerender(<ChatAnniversaryEffect hasMessages={true} now={IN_WINDOW} />);
    expect(container.innerHTML).toBe("");
  });

  it("fades out on dismiss, remembers it for this run only, and stays hidden on remount", () => {
    vi.useFakeTimers();
    const { container, unmount } = render(<ChatAnniversaryEffect now={IN_WINDOW} />);

    fireEvent.click(screen.getByRole("button", { name: "Hide the anniversary effect" }));

    expect(sessionStorage.getItem(ANNIVERSARY_DISMISSED_STORAGE_KEY)).toBe("1");
    expect(localStorage.getItem(ANNIVERSARY_DISMISSED_STORAGE_KEY)).toBeNull();
    expect(container.querySelector('[data-anniversary-backdrop="true"]')).toHaveAttribute(
      "data-anniversary-exiting",
      "true",
    );
    expect(container.querySelector('[data-anniversary-tagline="true"]')).toHaveAttribute(
      "data-anniversary-exiting",
      "true",
    );

    act(() => {
      vi.advanceTimersByTime(ANNIVERSARY_FADE_OUT_MS);
    });
    expect(container.innerHTML).toBe("");

    unmount();
    const remounted = render(<ChatAnniversaryEffect now={IN_WINDOW} />);
    expect(remounted.container.innerHTML).toBe("");
  });

  it("silently degrades to session-only hide when storage throws", () => {
    vi.useFakeTimers();
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("Storage blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("Storage blocked");
    });

    const { container, unmount } = render(<ChatAnniversaryEffect now={IN_WINDOW} />);
    fireEvent.click(screen.getByRole("button", { name: "Hide the anniversary effect" }));

    act(() => {
      vi.advanceTimersByTime(ANNIVERSARY_FADE_OUT_MS);
    });
    expect(container.innerHTML).toBe("");

    unmount();
    const remounted = render(<ChatAnniversaryEffect now={IN_WINDOW} />);
    expect(remounted.container.innerHTML).toBe("");
  });

  it("clears its fade-out timer when unmounted mid-fade", () => {
    vi.useFakeTimers();
    const { unmount } = render(<ChatAnniversaryEffect now={IN_WINDOW} />);

    fireEvent.click(screen.getByRole("button", { name: "Hide the anniversary effect" }));
    expect(vi.getTimerCount()).toBe(1);

    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
