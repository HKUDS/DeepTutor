import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SkillInstallCards } from "@/components/chat/home/SkillInstallCards";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { extractSkillInstallOffers } from "@/lib/skill-install";

const apiFetch = vi.hoisted(() => vi.fn());
const listSkills = vi.hoisted(() => vi.fn());
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      key.replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(values?.[name])),
  }),
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  apiFetch,
}));
vi.mock("@/lib/skills-api", () => ({ listSkills, invalidateSkillsCache: vi.fn() }));

const payload = {
  session_id: "s1",
  workspace_id: "ws_1",
  attachment_id: "a1",
  folder: "pack/demo",
  rename_to: "",
  fallback_description: "",
  name: "demo",
  description: "Shows things",
  file_count: 3,
  script_count: 1,
  skipped: ["a.png", "b.png", "c.png", "d.png"],
};

function offered(skill_install: unknown): StreamEvent {
  return {
    type: "tool_result",
    metadata: { tool_metadata: { skill_install } },
  } as unknown as StreamEvent;
}

const show = () =>
  render(<SkillInstallCards offers={extractSkillInstallOffers([offered(payload)])} />);

const sentBody = (call: number) => JSON.parse(apiFetch.mock.calls[call][1].body);

beforeEach(() => {
  vi.clearAllMocks();
  listSkills.mockResolvedValue([]);
  apiFetch.mockImplementation(async () =>
    Response.json({ name: "demo", added_to_workspace: false }),
  );
});

describe("extractSkillInstallOffers", () => {
  it("keeps the latest offer for each skill and drops malformed ones", () => {
    const offers = extractSkillInstallOffers([
      offered(payload),
      offered({ ...payload, name: "renamed" }),
      offered({ ...payload, folder: "pack/other", name: "other" }),
      offered({ name: "no attachment" }),
      { type: "tool_result", metadata: { skill_install: payload } } as unknown as StreamEvent,
    ]);
    expect(offers.map((offer) => offer.name)).toEqual(["renamed", "other"]);
  });
});

describe("install card", () => {
  it("says what is inside and installs only after a click", async () => {
    show();
    await waitFor(() => expect(listSkills).toHaveBeenCalled());
    expect(screen.getByText("Shows things")).toBeInTheDocument();
    expect(screen.getByText(/Includes scripts/)).toBeInTheDocument();
    expect(screen.getByText("Not included: a.png, b.png, c.png +1")).toBeInTheDocument();
    expect(apiFetch).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Install" }));
    expect(await screen.findByText("Installed")).toBeInTheDocument();
    const url = new URL(String(apiFetch.mock.calls[0][0]), "http://localhost");
    expect(url.pathname).toBe("/api/sessions/s1/attachments/a1/skill");
    expect(url.searchParams.get("dt_workspace")).toBe("ws_1");
    expect(sentBody(0)).toMatchObject({ folder: "pack/demo", replace: false });
  });

  it("asks before replacing a skill of the same name", async () => {
    listSkills.mockResolvedValue([{ name: "demo", source: "user" }]);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Replace" }));
    expect(await screen.findByText("Installed")).toBeInTheDocument();
    expect(sentBody(0).replace).toBe(true);
  });

  it("does not treat a built-in skill as the user's own", async () => {
    listSkills.mockResolvedValue([{ name: "demo", source: "builtin" }]);
    show();
    await waitFor(() => expect(listSkills).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Install" })).toBeInTheDocument();
  });

  it("turns into a replace question when the server finds the name taken", async () => {
    apiFetch.mockResolvedValueOnce(Response.json({ detail: "taken" }, { status: 409 }));
    show();
    fireEvent.click(screen.getByRole("button", { name: "Install" }));
    fireEvent.click(await screen.findByRole("button", { name: "Replace" }));
    expect(await screen.findByText("Installed")).toBeInTheDocument();
    expect([sentBody(0).replace, sentBody(1).replace]).toEqual([false, true]);
  });

  it("shows why an install failed and says when the workspace was updated", async () => {
    apiFetch
      .mockResolvedValueOnce(Response.json({ detail: "Attachment was deleted" }, { status: 400 }))
      .mockResolvedValueOnce(Response.json({ name: "demo", added_to_workspace: true }));
    show();
    fireEvent.click(screen.getByRole("button", { name: "Install" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Attachment was deleted");
    fireEvent.click(screen.getByRole("button", { name: "Install" }));
    expect(await screen.findByText("Also enabled in this workspace")).toBeInTheDocument();
  });
});
