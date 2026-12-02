import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LearnerPoints } from "@/components/coco/points/LearnerPoints";
import { ParentPoints } from "@/components/coco/points/ParentPoints";
import * as api from "@/components/coco/progress/api";

vi.mock("@/components/coco/progress/api", async (importOriginal) => ({
  ...(await importOriginal<typeof api>()),
  fetchMyPoints: vi.fn(),
  redeemReward: vi.fn(),
  fetchLearnerPoints: vi.fn(),
  decideRedemption: vi.fn(),
  addReward: vi.fn(),
  updateReward: vi.fn(),
  removeReward: vi.fn(),
}));

const report = (overrides: Partial<api.PointsReport> = {}): api.PointsReport => ({
  earned: {
    items: [
      { kind: "video", label: "看完的视频", each: 10, count: 3, points: 30 },
      { kind: "question", label: "做对的题", each: 5, count: 4, points: 20 },
      { kind: "streak_day", label: "连续学习的天数", each: 2, count: 1, points: 2 },
    ],
    total: 52,
  },
  spent: 0,
  balance: 52,
  rewards: [
    { reward_id: "r_small", title: "贴纸", cost: 20, active: true },
    { reward_id: "r_big", title: "去游乐园", cost: 500, active: true },
  ],
  redemptions: [],
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.fetchMyPoints).mockResolvedValue(report());
  vi.mocked(api.fetchLearnerPoints).mockResolvedValue(report());
});

describe("LearnerPoints", () => {
  it("shows her balance, how it was earned, and what is still out of reach", async () => {
    render(<LearnerPoints />);
    expect(await screen.findByLabelText("积分 52")).toBeTruthy();
    expect(screen.getByText(/看完的视频 3 × 10/)).toBeTruthy();
    expect(screen.getByText("还差 448 分")).toBeTruthy();
  });

  it("asks once more before spending points", async () => {
    vi.mocked(api.redeemReward).mockResolvedValue({} as api.Redemption);
    render(<LearnerPoints />);
    fireEvent.click(await screen.findByRole("button", { name: "兑换" }));
    expect(api.redeemReward).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确定用 20 分换" }));
    await waitFor(() => expect(api.redeemReward).toHaveBeenCalledWith("r_small"));
    expect(await screen.findByText("换好啦！「贴纸」等爸爸妈妈兑现。")).toBeTruthy();
    expect(api.fetchMyPoints).toHaveBeenCalledTimes(2); // reloaded after the exchange
  });

  it("shows the server's reason when the exchange is refused", async () => {
    vi.mocked(api.redeemReward).mockRejectedValue(new api.CocoRequestError("积分不够", 409));
    render(<LearnerPoints />);
    fireEvent.click(await screen.findByRole("button", { name: "兑换" }));
    fireEvent.click(screen.getByRole("button", { name: "确定用 20 分换" }));
    expect(await screen.findByText("积分不够")).toBeTruthy();
  });
});

describe("ParentPoints", () => {
  const pending: api.Redemption = {
    redemption_id: "rdm_1",
    reward_id: "r_small",
    title: "贴纸",
    cost: 20,
    status: "pending",
    requested_at: 1_796_000_000,
    decided_at: null,
  };

  it("fulfils or refunds a pending exchange", async () => {
    vi.mocked(api.fetchLearnerPoints).mockResolvedValue(report({ redemptions: [pending] }));
    vi.mocked(api.decideRedemption).mockResolvedValue({ ...pending, status: "fulfilled" });
    render(<ParentPoints userId="u_coco" />);
    fireEvent.click(await screen.findByRole("button", { name: "已兑现" }));
    await waitFor(() =>
      expect(api.decideRedemption).toHaveBeenCalledWith("u_coco", "rdm_1", "fulfilled"),
    );
    fireEvent.click(screen.getByRole("button", { name: "退回积分" }));
    await waitFor(() =>
      expect(api.decideRedemption).toHaveBeenCalledWith("u_coco", "rdm_1", "refunded"),
    );
  });

  it("adds, edits and removes rewards", async () => {
    vi.mocked(api.addReward).mockResolvedValue({} as api.Reward);
    vi.mocked(api.updateReward).mockResolvedValue({} as api.Reward);
    vi.mocked(api.removeReward).mockResolvedValue({ ok: true });
    render(<ParentPoints userId="u_coco" />);
    await screen.findByLabelText("积分 52");
    fireEvent.change(screen.getByLabelText("新奖励名称"), { target: { value: "看电影" } });
    fireEvent.change(screen.getByLabelText("新奖励所需积分"), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("button", { name: "添加" }));
    await waitFor(() => expect(api.addReward).toHaveBeenCalledWith("看电影", 100));

    const [firstCost] = screen.getAllByLabelText("所需积分");
    fireEvent.change(firstCost, { target: { value: "25" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(api.updateReward).toHaveBeenCalledWith("r_small", "贴纸", 25));

    fireEvent.click(screen.getAllByRole("button", { name: "删除" })[1]);
    await waitFor(() => expect(api.removeReward).toHaveBeenCalledWith("r_big"));
  });

  it("shows why a reward could not be saved", async () => {
    vi.mocked(api.addReward).mockRejectedValue(
      new api.CocoRequestError("所需积分要在 1 到 100000 之间", 422),
    );
    render(<ParentPoints userId="u_coco" />);
    await screen.findByLabelText("积分 52");
    fireEvent.change(screen.getByLabelText("新奖励名称"), { target: { value: "x" } });
    fireEvent.change(screen.getByLabelText("新奖励所需积分"), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "添加" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("所需积分要在 1 到 100000 之间");
  });
});
