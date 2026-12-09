import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { PartnerNavigation } from "@/components/sidebar/PartnerNavigation";
import { initI18n } from "@/i18n/init";
import { invalidateClientCache } from "@/lib/client-cache";

vi.mock("next/navigation", () => ({
  usePathname: () => "/partners",
  useSearchParams: () => new URLSearchParams(),
}));

initI18n("en");

afterEach(() => {
  invalidateClientCache("navigation:partners");
  vi.unstubAllGlobals();
});

it("shows the sidebar permission denial without empty counts or creation links", async () => {
  vi.stubGlobal("fetch", async () => new Response(null, { status: 403 }));
  render(<PartnerNavigation />);

  expect(await screen.findByRole("status")).toHaveTextContent("You don't have access to partners");
  expect(screen.queryByText("No partners yet")).not.toBeInTheDocument();
  expect(screen.queryByText("0")).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /new partner|new group/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "All partners" })).toHaveAttribute("href", "/partners#partners");
});

it("offers a retry after a sidebar server failure and shows creation after an empty success", async () => {
  const fetch = vi.fn(async () => Response.json({
    partners: [], groups: [], sessions: [], unavailable: [],
  })).mockResolvedValueOnce(new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", fetch);
  render(<PartnerNavigation />);

  const retry = await screen.findByRole("button", { name: "Retry" });
  expect(screen.queryByText("No partners yet")).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "New partner" })).not.toBeInTheDocument();
  fireEvent.click(retry);

  expect(await screen.findByText("No partners yet")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "New partner" })).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(2);
});
