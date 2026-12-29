// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  MODELGO_SIDEBAR_DISMISS_KEY,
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

const nextFrames = () =>
  new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps the promo out of the server HTML until hydration", () => {
  expect(renderToString(<ModelGoPromoCard />)).toBe("");
});

const promo = () => screen.queryByRole("region", { name: "ModelGo is ready!" });

it("appears once, and not again even when nobody closed it", async () => {
  const { unmount } = render(<ModelGoPromoCard />, { wrapper: StrictMode });

  await waitFor(() => expect(promo()).toBeInTheDocument());
  expect(screen.getAllByRole("link")).toHaveLength(1);
  expect(
    screen.getByRole("link", { name: "Configure in Settings" }),
  ).toHaveAttribute("href", "/settings/quick-setup?add=1&vendor=modelgo");
  expect(localStorage.getItem(MODELGO_SIDEBAR_DISMISS_KEY)).toBe("1");

  unmount();
  render(<ModelGoPromoCard />);
  await nextFrames();
  expect(promo()).toBeNull();
});

it("closes with Dismiss", async () => {
  render(<ModelGoPromoCard />);
  fireEvent.click(await screen.findByRole("button", { name: "Dismiss" }));
  expect(promo()).toBeNull();
});

it("does not use up its one showing on a phone, where it is hidden", async () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  render(<ModelGoPromoCard />);
  await nextFrames();
  expect(promo()).toBeNull();
  expect(localStorage.getItem(MODELGO_SIDEBAR_DISMISS_KEY)).toBeNull();
});
