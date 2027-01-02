import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { PartnerNavigation } from "@/components/sidebar/PartnerNavigation";
import { usePartnerNavigation } from "@/hooks/usePartnerNavigation";
import { initI18n } from "@/i18n/init";
import { invalidateClientCache, readClientCache } from "@/lib/client-cache";

let pathname = "/partners";
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useSearchParams: () => new URLSearchParams(),
}));

initI18n("en");

afterEach(() => {
  pathname = "/partners";
  window.history.replaceState(null, "", "/");
  invalidateClientCache("navigation:partners");
  vi.unstubAllGlobals();
});

function navigationResponse(title?: string, unavailable: string[] = []) {
  return Response.json({
    partners: [],
    groups: [],
    sessions: title ? [{
      kind: "partner",
      owner_id: "ada",
      owner_name: "Ada",
      session_key: "chat",
      title,
      updated_at: 1,
    }] : [],
    unavailable,
  });
}

it("offers sign-in instead of retrying a 401 before auth is initialized", async () => {
  window.history.replaceState(null, "", "/partners?view=all#groups");
  vi.stubGlobal("fetch", async () => new Response(null, { status: 401 }));
  render(<PartnerNavigation />);

  expect(await screen.findByRole("status")).toHaveTextContent("Sign in to your account");
  expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute(
    "href", "/login?next=%2Fpartners%3Fview%3Dall%23groups",
  );
  expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "New partner" })).not.toBeInTheDocument();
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

it("sends only one retry while rapid clicks and a background refresh overlap", async () => {
  const pending = Promise.withResolvers<Response>();
  const fetch = vi.fn(async () => navigationResponse())
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockReturnValueOnce(pending.promise);
  vi.stubGlobal("fetch", fetch);
  const { container } = render(<PartnerNavigation />);

  const retry = await screen.findByRole("button", { name: "Retry" });
  act(() => {
    retry.click();
    retry.click();
    window.dispatchEvent(new Event("focus"));
  });
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  expect(container.querySelector('[aria-busy="true"]')).toBeInTheDocument();

  await act(async () => pending.resolve(navigationResponse()));
  expect(await screen.findByText("No partners yet")).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("ignores a retry response that arrives after the next route refresh", async () => {
  const pending = Promise.withResolvers<Response>();
  const fetch = vi.fn(async () => navigationResponse("Current conversation"))
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockReturnValueOnce(pending.promise);
  vi.stubGlobal("fetch", fetch);
  const { rerender } = render(<PartnerNavigation />);

  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  pathname = "/partners/ada";
  rerender(<PartnerNavigation />);
  expect(await screen.findByText("Current conversation")).toBeInTheDocument();

  await act(async () => pending.resolve(navigationResponse("Old conversation")));
  expect(screen.queryByText("Old conversation")).not.toBeInTheDocument();
  expect(screen.getByText("Current conversation")).toBeInTheDocument();
  expect(readClientCache("navigation:partners")).toMatchObject({
    sessions: [{ title: "Current conversation" }],
  });
});

it("keeps command palette results unsettled until the shared retry finishes", async () => {
  const pending = Promise.withResolvers<Response>();
  const fetch = vi.fn()
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockReturnValueOnce(pending.promise);
  vi.stubGlobal("fetch", fetch);
  const { result } = renderHook(() => usePartnerNavigation(true));

  expect(result.current.settled).toBe(false);
  await waitFor(() => expect(result.current).toMatchObject({ settled: true, error: true }));

  act(() => {
    window.dispatchEvent(new Event("focus"));
    result.current.retry();
    result.current.retry();
  });
  expect(result.current).toMatchObject({ settled: false, loading: true });
  expect(fetch).toHaveBeenCalledTimes(2);

  await act(async () => pending.resolve(navigationResponse()));
  expect(result.current).toMatchObject({ settled: true, loading: false, error: false });
});

it("keeps returned conversations visible and only shows an empty prompt after a complete result", async () => {
  const fetch = vi.fn(async () => navigationResponse())
    .mockResolvedValueOnce(navigationResponse("Available conversation", ["partner:bea"]))
    .mockResolvedValueOnce(navigationResponse(undefined, ["partner:bea"]));
  vi.stubGlobal("fetch", fetch);
  render(<PartnerNavigation />);

  expect(await screen.findByText("Available conversation")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByRole("button", { name: "Retry" });
  expect(screen.queryByText("Your conversations will appear here.")).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Your conversations will appear here.")).toBeInTheDocument();
});
