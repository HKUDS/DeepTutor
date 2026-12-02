import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  EpisodeMarkBadge,
  type EpisodeMarks,
  nextEpisode,
  useEpisodeMarks,
} from "@/components/coco/reading/EpisodeMarks";
import * as api from "@/components/coco/progress/api";

vi.mock("@/components/coco/progress/api", async (importOriginal) => ({
  ...(await importOriginal<typeof api>()),
  fetchEpisodeMarks: vi.fn(),
}));

const video = (id: string) => ({ material_id: id, render_mode: "video" });
const marks: EpisodeMarks = new Map([
  ["e1", { material_id: "e1", fraction: 1, status: "watched" }],
  ["e2", { material_id: "e2", fraction: 0.44, status: "started" }],
]);

describe("nextEpisode", () => {
  it("is the first video in list order that is not watched", () => {
    expect(nextEpisode([video("e1"), video("e2"), video("e3")], marks)).toBe("e2");
    expect(nextEpisode([video("e1"), video("e3")], marks)).toBe("e3");
    expect(nextEpisode([video("e1")], marks)).toBeNull();
  });

  it("skips documents", () => {
    expect(nextEpisode([{ material_id: "pdf", render_mode: "pdf" }, video("e3")], marks)).toBe(
      "e3",
    );
  });
});

describe("EpisodeMarkBadge", () => {
  it("marks a watched episode", () => {
    render(<EpisodeMarkBadge material={video("e1")} marks={marks} next={false} />);
    expect(screen.getByText("✓ 看完")).toBeTruthy();
  });

  it("shows how far a started episode is and that it comes next", () => {
    render(<EpisodeMarkBadge material={video("e2")} marks={marks} next />);
    expect(screen.getByText("接着看")).toBeTruthy();
    expect(screen.getByRole("progressbar", { name: "看到 44%" })).toBeTruthy();
  });

  it("calls an unopened next episode the next one, and leaves documents alone", () => {
    const { container, rerender } = render(
      <EpisodeMarkBadge material={video("e3")} marks={marks} next />,
    );
    expect(screen.getByText("下一集")).toBeTruthy();
    rerender(
      <EpisodeMarkBadge material={{ material_id: "e1", render_mode: "pdf" }} marks={marks} next />,
    );
    expect(container.textContent).toBe("");
  });
});

describe("useEpisodeMarks", () => {
  function Probe() {
    const loaded = useEpisodeMarks();
    return <span>{loaded.get("e1")?.status ?? "none"}</span>;
  }

  it("loads the marks once", async () => {
    vi.mocked(api.fetchEpisodeMarks).mockResolvedValue([...marks.values()]);
    render(<Probe />);
    await waitFor(() => expect(screen.getByText("watched")).toBeTruthy());
  });

  it("leaves the list unmarked when they cannot be read", async () => {
    vi.mocked(api.fetchEpisodeMarks).mockRejectedValue(new Error("403"));
    render(<Probe />);
    await waitFor(() => expect(api.fetchEpisodeMarks).toHaveBeenCalled());
    expect(screen.getByText("none")).toBeTruthy();
  });
});
