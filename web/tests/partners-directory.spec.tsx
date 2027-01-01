import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import PartnersPage from "@/app/(shell)/(workspace)/partners/page";
import { initI18n } from "@/i18n/init";

initI18n("en");

const partner = { partner_id: "ada", name: "Ada", channels: [] };
const otherPartner = { partner_id: "bea", name: "Bea", channels: [] };
const group = {
  group_id: "study",
  name: "Study circle",
  member_ids: ["ada", "bea"],
  members: [],
};

function renderDirectory(partners: () => Promise<Response>, groups: () => Promise<Response>) {
  const listPartners = vi.fn(partners);
  const listGroups = vi.fn(groups);
  vi.stubGlobal("fetch", (input: string) => {
    switch (new URL(input, window.location.origin).pathname) {
      case "/api/partners":
        return listPartners();
      case "/api/partner-groups":
        return listGroups();
      default:
        throw new Error(`Unexpected request: ${input}`);
    }
  });
  render(<PartnersPage />);
  return { listPartners, listGroups };
}

afterEach(() => vi.unstubAllGlobals());

it("offers partner creation for a successful empty list", async () => {
  renderDirectory(async () => Response.json([]), async () => Response.json([]));

  expect(await screen.findByText("No partners yet")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Create your first partner" })).toHaveAttribute(
    "href", "/partners/new",
  );
  expect(screen.getByRole("link", { name: "New partner" })).toBeInTheDocument();
  const groupsSection = screen.getByRole("region", { name: "Groups" });
  expect(groupsSection).toHaveAttribute("id", "groups");
  expect(await within(groupsSection).findByText("No partner groups yet")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("shows both permission denials without showing empty or creation states", async () => {
  const denied = async () => Response.json({ detail: "Surface disabled" }, { status: 403 });
  renderDirectory(denied, denied);

  expect(await screen.findByText("You don't have access to partners")).toBeInTheDocument();
  expect(await screen.findByText("You don't have access to groups")).toBeInTheDocument();
  expect(screen.getAllByRole("alert")).toHaveLength(2);
  expect(screen.queryByText("No partners yet")).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /new partner|first partner|new group/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
});

it.each(["partners", "groups"] as const)(
  "offers sign-in when the %s request gets a 401 before auth is initialized",
  async (deniedList) => {
    const unauthorized = async () => new Response(null, { status: 401 });
    renderDirectory(
      deniedList === "partners" ? unauthorized : async () => Response.json([partner]),
      deniedList === "groups" ? unauthorized : async () => Response.json([group]),
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Sign in to your account");
    expect(within(alert).getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login?next=%2F");
    expect(within(alert).queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    expect(await screen.findByRole("link", { name: deniedList === "partners" ? /Study circle/ : /Ada/ }))
      .toBeInTheDocument();
  },
);

it("lets users retry a network failure without reloading the groups", async () => {
  const partners = vi.fn(async () => Response.json([]))
    .mockRejectedValueOnce(new TypeError("Failed to fetch"));
  const { listGroups } = renderDirectory(partners, async () => Response.json([group]));

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Could not load partners");
  expect(screen.queryByText("No partners yet")).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /new partner|first partner/i })).not.toBeInTheDocument();
  const groupLink = await screen.findByRole("link", { name: /Study circle/ });
  fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
  expect(groupLink).toBeInTheDocument();

  expect(await screen.findByText("No partners yet")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(partners).toHaveBeenCalledTimes(2);
  expect(listGroups).toHaveBeenCalledTimes(1);
});

it("keeps partners visible and lets users retry a group server failure", async () => {
  const groups = vi.fn(async () => Response.json([group]))
    .mockResolvedValueOnce(new Response("Service unavailable", { status: 503 }));
  const { listPartners } = renderDirectory(
    async () => Response.json([partner, otherPartner]),
    groups,
  );

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Could not load groups");
  const partnerLink = await screen.findByRole("link", { name: /Ada/ });
  expect(screen.queryByRole("link", { name: "New group" })).not.toBeInTheDocument();
  fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
  expect(partnerLink).toBeInTheDocument();

  expect(await screen.findByRole("link", { name: /Study circle/ })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "New group" })).toBeInTheDocument();
  expect(listPartners).toHaveBeenCalledTimes(1);
  expect(groups).toHaveBeenCalledTimes(2);
});

it("keeps existing groups visible when partners are forbidden", async () => {
  renderDirectory(async () => new Response(null, { status: 403 }), async () => Response.json([group]));

  expect(await screen.findByRole("alert")).toHaveTextContent("You don't have access to partners");
  expect(await screen.findByRole("link", { name: /Study circle/ })).toHaveAttribute(
    "href", "/partners/groups/study",
  );
  expect(screen.queryByText("No partners yet")).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /new partner|first partner|new group/i })).not.toBeInTheDocument();
});

it("shows a group permission denial even when the partner list is empty", async () => {
  renderDirectory(async () => Response.json([]), async () => new Response(null, { status: 403 }));

  expect(await screen.findByRole("alert")).toHaveTextContent("You don't have access to groups");
  expect(await screen.findByText("No partners yet")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Create your first partner" })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "New group" })).not.toBeInTheDocument();
});

it.each(["failed", "empty"] as const)(
  "keeps the groups section focused during a single slow retry when partners are %s",
  async (partnerState) => {
    const pending = Promise.withResolvers<Response>();
    const unavailable = () => new Response(null, { status: 503 });
    const groups = vi.fn(() => pending.promise).mockResolvedValueOnce(unavailable());
    const { listPartners, listGroups } = renderDirectory(
      async () => partnerState === "failed" ? unavailable() : Response.json([]),
      groups,
    );

    const section = await screen.findByRole("region", { name: "Groups" });
    const status = within(section).getByRole("status");
    expect(status).toBeEmptyDOMElement();
    const retry = await within(section).findByRole("button", { name: "Retry" });
    const partnerMessage = partnerState === "failed" ? "Could not load partners" : "No partners yet";
    expect(await screen.findByText(partnerMessage)).toBeInTheDocument();
    retry.focus();
    // Commit each click so React batching cannot hide extra requests.
    for (let click = 0; click < 5; click++) {
      act(() => retry.click());
    }

    expect(section).toHaveFocus();
    expect(retry).toHaveAttribute("aria-disabled", "true");
    expect(within(section).getByRole("status")).toBe(status);
    expect(status).toHaveTextContent("Loading...");
    expect(within(section).queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText(partnerMessage)).toBeInTheDocument();
    expect(listPartners).toHaveBeenCalledTimes(1);
    expect(listGroups).toHaveBeenCalledTimes(2);

    await act(async () => pending.resolve(Response.json(partnerState === "failed" ? [group] : [])));
    expect(section).toHaveFocus();
    expect(within(section).getByRole("status")).toBe(status);
    if (partnerState === "failed") {
      expect(status).toHaveTextContent("Done");
      expect(within(section).getByRole("link", { name: /Study circle/ })).toBeInTheDocument();
    } else {
      expect(status).toHaveTextContent("No partner groups yet");
      expect(within(section).getAllByText("No partner groups yet")).toHaveLength(2);
    }
    expect(screen.getByText(partnerMessage)).toBeInTheDocument();
    expect(listPartners).toHaveBeenCalledTimes(1);
    expect(listGroups).toHaveBeenCalledTimes(2);
  },
);

it("announces a failed retry through the previously mounted status without a second alert", async () => {
  const unavailable = () => new Response(null, { status: 503 });
  const pending = Promise.withResolvers<Response>();
  renderDirectory(async () => Response.json([]), vi.fn(() => pending.promise).mockResolvedValueOnce(unavailable()));

  const section = screen.getByRole("region", { name: "Groups" });
  const status = within(section).getByRole("status");
  expect(status).toBeEmptyDOMElement();
  fireEvent.click(await within(section).findByRole("button", { name: "Retry" }));
  expect(status).toHaveTextContent("Loading...");
  await act(async () => pending.resolve(unavailable()));

  expect(within(section).getByRole("status")).toBe(status);
  expect(status).toHaveTextContent("Could not load groups");
  expect(within(section).queryByRole("alert")).not.toBeInTheDocument();
  expect(within(section).getByRole("button", { name: "Retry" })).not.toHaveAttribute("aria-disabled");
  expect(section).toHaveFocus();
});
