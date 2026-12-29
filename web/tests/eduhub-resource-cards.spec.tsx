import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { EduHubResourceCards } from "@/components/chat/home/EduHubResourceCards";
import { extractEduHubResources, lessonDocument, reportedLessonHeight } from "@/lib/eduhub-resources";
import type { StreamEvent } from "@/features/chat/model/protocol";

const apiFetch = vi.hoisted(() => vi.fn());
const installSkillFromHub = vi.hoisted(() => vi.fn());
const listSkills = vi.hoisted(() => vi.fn());
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "zh" } }),
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  apiFetch,
}));
vi.mock("@/lib/skills-api", () => ({ installSkillFromHub, listSkills }));

const lesson = {
  id: "interactive:HKUDS/wave-lab",
  kind: "interactive",
  owner: "HKUDS",
  slug: "wave-lab",
  name: "Wave interference",
  name_zh: "波的干涉",
  summary: "Slide two waves.",
  web_url: "https://deeptutor.info/eduhub/",
};
const skill = {
  id: "skill:deeptutor/calculus",
  kind: "skill",
  owner: "deeptutor",
  slug: "calculus",
  name: "Calculus",
  web_url: "javascript:alert(1)",
};

function present(items: unknown[]): StreamEvent {
  return {
    type: "tool_result",
    metadata: { tool_metadata: { eduhub_resources: { items } } },
  } as unknown as StreamEvent;
}

function show(items: unknown[]) {
  const resources = extractEduHubResources([present(items)]);
  return render(<EduHubResourceCards resources={resources!} />);
}

const open = () => fireEvent.click(screen.getByRole("button", { name: "Open" }));

beforeEach(() => {
  vi.clearAllMocks();
  listSkills.mockResolvedValue([]);
  apiFetch.mockImplementation(async () =>
    Response.json({ html: "<!doctype html><p>lesson</p>" }),
  );
});

describe("extractEduHubResources", () => {
  it("merges repeated offers, drops junk and refuses non-web links", () => {
    const found = extractEduHubResources([
      present([lesson, { kind: "skill" }]),
      present([lesson, skill]),
    ]);
    expect(found?.items.map((item) => item.id)).toEqual([lesson.id, skill.id]);
    expect(found?.items[1].webUrl).toBe("");
  });

  it("finds nothing in an ordinary turn", () => {
    expect(extractEduHubResources([])).toBeNull();
  });
});

describe("lesson card", () => {
  it("loads nothing until opened, then runs in place, sandboxed and offline", async () => {
    show([lesson]);
    expect(apiFetch).not.toHaveBeenCalled();
    open();
    const frame = await screen.findByTitle("波的干涉");
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    const source = frame.getAttribute("srcdoc")!;
    expect(source.indexOf("default-src 'none'")).toBeLessThan(source.indexOf("lesson"));
    fireEvent.click(screen.getByRole("button", { name: "Collapse" }));
    expect(screen.queryByTitle("波的干涉")).toBeNull();
  });

  it("takes the height its own frame reports, and nobody else's", async () => {
    show([lesson]);
    open();
    const frame = (await screen.findByTitle("波的干涉")) as HTMLIFrameElement;
    const stage = screen.getByRole("article").lastElementChild as HTMLElement;
    const report = (height: number, source: Window | null) =>
      fireEvent(
        window,
        new MessageEvent("message", {
          data: { type: "deeptutor:lesson-height", height },
          source,
        }),
      );
    report(900, window);
    expect(stage.style.height).toBe("420px");
    report(610, frame.contentWindow);
    expect(stage.style.height).toBe("611px");
  });

  it("ignores unusable heights", () => {
    const read = (height: unknown) =>
      reportedLessonHeight({ type: "deeptutor:lesson-height", height });
    expect([read(NaN), read("500"), read(3), reportedLessonHeight(null)]).toEqual([0, 0, 0, 0]);
    expect(read(1e9)).toBe(2000);
  });

  it("offers a retry when the lesson cannot be loaded", async () => {
    apiFetch.mockRejectedValueOnce(new Error("offline"));
    show([lesson]);
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByTitle("波的干涉")).toBeInTheDocument();
  });

  it("puts the policy before the lesson's own markup", () => {
    expect(lessonDocument("\n<!DOCTYPE html><script>1</script>")).toMatch(
      /^<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy"[^>]*><script>/,
    );
  });
});

describe("skill card", () => {
  it("installs only after a click, always from EduHub", async () => {
    installSkillFromHub.mockResolvedValue({ name: "calculus" });
    show([skill]);
    await waitFor(() => expect(listSkills).toHaveBeenCalled());
    expect(installSkillFromHub).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Install" }));
    expect(await screen.findByText("Installed")).toBeInTheDocument();
    expect(installSkillFromHub).toHaveBeenCalledWith("eduhub:deeptutor/calculus");
  });

  it("shows why an install failed and lets the user try again", async () => {
    installSkillFromHub.mockRejectedValue(new Error("Skill already exists: calculus"));
    show([skill]);
    fireEvent.click(screen.getByRole("button", { name: "Install" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already exists");
    expect(screen.getByRole("button", { name: "Install" })).toBeEnabled();
  });

  it("recognises a skill that is already installed", async () => {
    listSkills.mockResolvedValue([{ name: "calculus", tags: ["eduhub"] }]);
    show([skill]);
    expect(await screen.findByText("Installed")).toBeInTheDocument();
  });
});
