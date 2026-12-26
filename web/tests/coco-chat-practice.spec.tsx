import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  ChatList,
  DraftQuestion,
} from "@/components/coco/chatpractice/api";
import {
  editable,
  importPayload,
  numberChanges,
  togglePhoto,
} from "@/components/coco/chatpractice/drafts";

const api = vi.hoisted(() => ({
  fetchChats: vi.fn(),
  draftChat: vi.fn(),
  importChats: vi.fn(),
}));
vi.mock("@/components/coco/chatpractice/api", async (original) => ({
  ...(await original<object>()),
  ...api,
}));

import { ChatPractice } from "@/components/coco/chatpractice/ChatPractice";

const ORIGINAL: DraftQuestion = {
  group: 0,
  origin: "原题",
  question: "长方形周长 92 厘米，长比宽多 20 厘米，长是多少？",
  answer: "56 厘米",
  explanation: "长＋宽＝46。",
  kind: "填空",
  options: [],
  solved: "老师带着做出",
  photos: [2],
};
const PHOTOS = [
  {
    number: 1,
    session_id: "s1",
    attachment_id: "a1",
    filename: "image.png",
    found: true,
  },
  {
    number: 2,
    session_id: "s1",
    attachment_id: "a2",
    filename: "image.png",
    found: true,
  },
];
const VARIANT: DraftQuestion = {
  ...ORIGINAL,
  origin: "同类题",
  question: "长方形周长 60 厘米，长比宽多 10 厘米，长是多少？",
  answer: "20 厘米",
  solved: "",
  photos: [],
};
const SOLO: DraftQuestion = {
  ...ORIGINAL,
  group: 1,
  question: "1+1=?",
  answer: "2",
  solved: "自己做出来",
};

describe("draft helpers", () => {
  it("says which numbers a 同类题 changed", () => {
    expect(numberChanges("DG 长 21，EB 长 19", "DG 长 25，EB 长 17")).toBe(
      "换了数字：21→25，19→17",
    );
    expect(numberChanges("1 和 2", "1 和 2 和 3")).toBe("换了数字或说法");
    expect(numberChanges("求 5 的一半", "5 的一半是多少")).toBe(
      "数字没变，换了说法",
    );
  });

  it("keeps the photos the problem came from", () => {
    const row = editable(ORIGINAL, "s1", "标题", PHOTOS);
    expect(row.photos.map((p) => p.attachment_id)).toEqual(["a2"]);
    expect(importPayload("2026-12-03", [row]).questions[0].photos).toEqual([
      { session_id: "s1", attachment_id: "a2", filename: "image.png" },
    ]);
    const missing = PHOTOS.map((p) => ({ ...p, found: false }));
    expect(editable(ORIGINAL, "s1", "标题", missing).photos).toEqual([]);
  });

  it("offers every photo of the conversation on an original only", () => {
    const row = editable(ORIGINAL, "s1", "标题", PHOTOS);
    expect(row.allPhotos.map((p) => p.number)).toEqual([1, 2]);
    expect(editable(VARIANT, "s1", "标题", PHOTOS).allPhotos).toEqual([]);
    const both = togglePhoto(row, PHOTOS[0]);
    expect(both.photos.map((p) => p.number)).toEqual([1, 2]);
    expect(togglePhoto(both, PHOTOS[1]).photos.map((p) => p.number)).toEqual([
      1,
    ]);
    expect(row.photos.map((p) => p.number)).toEqual([2]); // unchanged
  });

  it("reviews only originals she did not solve on her own", () => {
    expect(editable(ORIGINAL, "s1", "标题").review).toBe(true);
    expect(editable(VARIANT, "s1", "标题").review).toBe(false);
    expect(editable(SOLO, "s1", "标题").review).toBe(false);
    expect(editable(SOLO, "s1", "标题").include).toBe(true);
  });

  it("builds the import body from included questions only", () => {
    const rows = [
      editable(ORIGINAL, "s1", "这题用方程怎么解？"),
      { ...editable(VARIANT, "s1", "这题用方程怎么解？"), include: false },
      editable(SOLO, "s2", "算一算"),
    ];
    const body = importPayload("2026-12-03", rows);
    expect(body.day).toBe("2026-12-03");
    expect(body.sessions).toEqual(["s1", "s2"]);
    expect(body.questions.map((q) => q.question)).toEqual([
      ORIGINAL.question,
      "1+1=?",
    ]);
    expect(body.questions[0]).toMatchObject({
      answer: "56 厘米",
      kind: "填空",
      review: true,
      source: "这题用方程怎么解？",
    });
  });
});

const LIST: ChatList = {
  day: "2026-12-03",
  days: [
    { date: "2026-12-02", count: 1 },
    { date: "2026-12-03", count: 2 },
  ],
  conversations: [
    {
      session_id: "s1",
      title: "这题用方程怎么解？",
      first_at: 1,
      last_at: 2,
      asked: 39,
      photos: 8,
      first_question: "这题用方程怎么解？",
      organized: null,
    },
    {
      session_id: "s2",
      title: "周末去哪玩",
      first_at: 1,
      last_at: 3,
      asked: 2,
      photos: 0,
      first_question: "周末去哪玩",
      organized: { at: 1796300000, questions: 3 },
    },
  ],
};

describe("chat practice section", () => {
  beforeEach(() => {
    api.fetchChats.mockReset().mockResolvedValue(LIST);
    api.draftChat.mockReset();
    api.importChats.mockReset();
  });

  it("lists the day's conversations and marks organized ones", async () => {
    render(<ChatPractice userId="u1" />);
    expect(await screen.findByText("这题用方程怎么解？")).toBeTruthy();
    expect(screen.getByText(/已整理/)).toBeTruthy();
    expect(screen.getByText(/39 条.*8 张照片/)).toBeTruthy();
  });

  it("drafts the chosen conversations, lets the parent edit, and imports", async () => {
    api.draftChat.mockResolvedValue({
      questions: [ORIGINAL, VARIANT],
      problems: ["第2题：缺少答案"],
      photos: PHOTOS,
    });
    api.importChats.mockResolvedValue({ created: 2, duplicates: 0, review: 1 });
    render(<ChatPractice userId="u1" />);
    fireEvent.click(await screen.findByLabelText("选择 这题用方程怎么解？"));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /生成练习草稿/ }));
    });
    expect(api.draftChat).toHaveBeenCalledWith("u1", "s1");
    expect(await screen.findByDisplayValue("56 厘米")).toBeTruthy();
    expect(screen.getByText("第2题：缺少答案")).toBeTruthy();
    expect(screen.getByText("换了数字：92→60，20→10")).toBeTruthy();
    const second = screen.getByRole("button", { name: "照片2" });
    const first = screen.getByRole("button", { name: "照片1" });
    expect(second.getAttribute("aria-pressed")).toBe("true"); // AI's pick
    expect(first.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(second);
    fireEvent.click(first);
    expect(first.getAttribute("aria-pressed")).toBe("true");
    fireEvent.change(screen.getByDisplayValue("56 厘米"), {
      target: { value: "56厘米" },
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /导入到题库/ }));
    });
    const [userId, body] = api.importChats.mock.calls[0];
    expect(userId).toBe("u1");
    expect(body.questions[0].answer).toBe("56厘米");
    expect(body.questions).toHaveLength(2);
    expect(body.questions[0].photos).toEqual([
      { session_id: "s1", attachment_id: "a1", filename: "image.png" },
    ]); // the parent swapped photo 2 for photo 1
    await waitFor(() => expect(screen.getByText(/新增 2 道/)).toBeTruthy());
  });

  it("shows a draft failure for that conversation", async () => {
    api.draftChat.mockRejectedValue(new Error("整理失败：模型暂时不可用"));
    render(<ChatPractice userId="u1" />);
    fireEvent.click(await screen.findByLabelText("选择 这题用方程怎么解？"));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /生成练习草稿/ }));
    });
    expect(await screen.findByText(/模型暂时不可用/)).toBeTruthy();
    expect(
      (screen.getByRole("button", { name: /导入到题库/ }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("switches day", async () => {
    render(<ChatPractice userId="u1" />);
    fireEvent.click(await screen.findByRole("button", { name: /12-02/ }));
    await waitFor(() =>
      expect(api.fetchChats).toHaveBeenLastCalledWith("u1", "2026-12-02"),
    );
  });
});
