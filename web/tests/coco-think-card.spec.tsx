import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CocoThinkCard, {
  cardRequest,
  SHOW_AFTER_MS,
  type ChatMessageLike,
} from "@/components/coco/chat/ThinkCard";

const auth = vi.hoisted(() => ({ learningPolicy: { allowedSurfaces: ["chat"] } as object | null }));
const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/lib/auth", () => ({
  fetchAuthStatus: async () => ({ learning_policy: auth.learningPolicy }),
}));
vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: api.apiFetch,
}));

const tutor: ChatMessageLike = { role: "assistant", content: "上一题讲完了。" };
const question: ChatMessageLike = {
  role: "user",
  content: "这道题不会",
  attachments: [{ type: "image", base64: "QUJD", mime_type: "image/jpeg" }],
};
const messages = [{ role: "user", content: "你好" }, tutor, question];

function reply(body: object) {
  return { ok: true, json: async () => body } as Response;
}

async function flush() {
  for (let i = 0; i < 5; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("cardRequest", () => {
  it("sends her words, the tutor's last reply and her picture", () => {
    expect(cardRequest(messages, question)).toEqual({
      text: "这道题不会",
      previous: "上一题讲完了。",
      image: "data:image/jpeg;base64,QUJD",
    });
  });

  it("works for a first message without a picture", () => {
    const first = { role: "user", content: "为什么要除以四" };
    expect(cardRequest([first], first)).toEqual({ text: "为什么要除以四", previous: "", image: null });
  });
});

describe("CocoThinkCard", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    auth.learningPolicy = { allowedSurfaces: ["chat"] };
    api.apiFetch.mockReset();
    api.apiFetch.mockResolvedValue(reply({ show: true, kind: "想一想", text: "先数一数有几个圆" }));
  });
  afterEach(() => vi.useRealTimers());

  it("appears only after a real wait, then shrinks to a line once the answer starts", async () => {
    const start = Date.now() / 1000;
    const { rerender } = render(<CocoThinkCard messages={messages} user={question} answer="" startedAt={start} />);
    await flush();
    expect(api.apiFetch).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("coco-think-card")).toBeNull();

    await act(async () => {
      vi.advanceTimersByTime(SHOW_AFTER_MS);
    });
    expect(screen.getByTestId("coco-think-card").textContent).toContain("先数一数有几个圆");

    rerender(<CocoThinkCard messages={messages} user={question} answer="好，我们来看" startedAt={start} />);
    expect(screen.queryByTestId("coco-think-card")).toBeNull();
    expect(screen.getByTestId("coco-think-line").textContent).toContain("先数一数有几个圆");
    expect(api.apiFetch).toHaveBeenCalledTimes(1);
  });

  it("stays hidden when the answer comes quickly", async () => {
    const start = Date.now() / 1000;
    const { rerender } = render(<CocoThinkCard messages={messages} user={question} answer="" startedAt={start} />);
    await flush();
    rerender(<CocoThinkCard messages={messages} user={question} answer="对，是 4。" startedAt={start} />);
    await act(async () => {
      vi.advanceTimersByTime(SHOW_AFTER_MS * 2);
    });
    expect(screen.queryByTestId("coco-think-card")).toBeNull();
    expect(screen.queryByTestId("coco-think-line")).toBeNull();
  });

  it("shows nothing when the helper decides no card is needed", async () => {
    api.apiFetch.mockResolvedValue(reply({ show: false, kind: "想一想", text: "" }));
    render(<CocoThinkCard messages={messages} user={question} answer="" startedAt={Date.now() / 1000 - 10} />);
    await flush();
    expect(screen.queryByTestId("coco-think-card")).toBeNull();
  });

  it("never asks for a card for a non-learner", async () => {
    auth.learningPolicy = null;
    render(<CocoThinkCard messages={messages} user={question} answer="" startedAt={Date.now() / 1000 - 10} />);
    await flush();
    expect(api.apiFetch).not.toHaveBeenCalled();
  });

  it("stays quiet when the request fails", async () => {
    api.apiFetch.mockRejectedValue(new Error("offline"));
    render(<CocoThinkCard messages={messages} user={question} answer="" startedAt={Date.now() / 1000 - 10} />);
    await flush();
    expect(screen.queryByTestId("coco-think-card")).toBeNull();
  });
});
