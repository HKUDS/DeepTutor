// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  MODELGO_SIDEBAR_DISMISS_KEY,
  MODELGO_SIDEBAR_URL,
  ModelGoPromoCard,
} from "@/components/sidebar/ModelGoPromoCard";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock("next/link", () => ({
  default: ({
    href,
    prefetch: _prefetch,
    children,
    ...rest
  }: {
    href: string;
    prefetch?: boolean;
    children: React.ReactNode;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
});

it("keeps the promo out of the server HTML until hydration", () => {
  expect(renderToString(<ModelGoPromoCard />)).toBe("");
});

it("shows the ModelGo promo card once and never reappears after dismissal", () => {
  const { unmount } = render(<ModelGoPromoCard />);

  expect(
    screen.getByRole("region", { name: "ModelGo is ready!" }),
  ).toBeTruthy();
  expect(screen.getByRole("link", { name: "Get ModelGo Key" })).toHaveAttribute(
    "href",
    MODELGO_SIDEBAR_URL,
  );
  expect(
    screen.getByRole("link", { name: "Configure in Settings" }),
  ).toHaveAttribute("href", "/settings/connections");

  fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(
    screen.queryByRole("region", { name: "ModelGo is ready!" }),
  ).toBeNull();
  expect(localStorage.getItem(MODELGO_SIDEBAR_DISMISS_KEY)).toBe("1");

  unmount();
  render(<ModelGoPromoCard />);
  expect(
    screen.queryByRole("region", { name: "ModelGo is ready!" }),
  ).toBeNull();
});

it("also permanently dismisses when clicking Not now", () => {
  const { unmount } = render(<ModelGoPromoCard />);
  fireEvent.click(screen.getByRole("button", { name: "Not now" }));
  expect(localStorage.getItem(MODELGO_SIDEBAR_DISMISS_KEY)).toBe("1");

  unmount();
  render(<ModelGoPromoCard />);
  expect(
    screen.queryByRole("region", { name: "ModelGo is ready!" }),
  ).toBeNull();
});
