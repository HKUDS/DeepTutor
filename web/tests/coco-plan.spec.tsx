import { act, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import CocoPlanCard from "@/components/coco/plan/CocoPlanCard";
import { isCocoPlanLang, stripCocoPlan } from "@/components/coco/plan/plan";
import { cardRequest } from "@/components/coco/chat/ThinkCard";

const auth = vi.hoisted(() => ({ learningPolicy: null as object | null }));
vi.mock("@/lib/auth", () => ({
  fetchAuthStatus: async () => ({ learning_policy: auth.learningPolicy }),
}));

const PLAN = "```coco-plan\n答案：5 平方厘米\n最短的路：连 BQ\n```\n";

describe("stripCocoPlan", () => {
  it("removes a closed plan and keeps the reply", () => {
    expect(stripCocoPlan(`${PLAN}\n你试过什么？`)).toBe("你试过什么？");
  });

  it("removes an unfinished plan while it streams", () => {
    expect(stripCocoPlan("```coco-plan\n答案：5 平方")).toBe("");
    expect(stripCocoPlan("```coco-plan")).toBe("");
  });

  it("keeps other fences and plain text untouched", () => {
    const text = "看图：\n\n```coco-figure\n{}\n```\n\n哪条边一样长？";
    expect(stripCocoPlan(text)).toBe(text);
    expect(stripCocoPlan("普通回复")).toBe("普通回复");
  });

  it("removes every plan in a reply", () => {
    expect(stripCocoPlan(`${PLAN}第一段\n${PLAN}第二段`)).toBe(
      "第一段\n第二段",
    );
  });
});

describe("isCocoPlanLang", () => {
  it("matches the language while it streams in", () => {
    expect(isCocoPlanLang("coco-plan")).toBe(true);
    expect(isCocoPlanLang("coco-pl")).toBe(true);
    expect(isCocoPlanLang("coco-bars")).toBe(false);
    expect(isCocoPlanLang("coco")).toBe(false);
  });
});

describe("CocoPlanCard", () => {
  async function renderCard() {
    render(<CocoPlanCard raw="答案：5 平方厘米" />);
    await act(async () => {
      await Promise.resolve();
    });
  }

  it("shows a parent the plan behind a toggle", async () => {
    auth.learningPolicy = null;
    await renderCard();
    expect(screen.getByText(/家长可看/)).toBeTruthy();
    expect(screen.getByText("答案：5 平方厘米")).toBeTruthy();
  });

  it("shows the child only that the tutor worked it through", async () => {
    auth.learningPolicy = { allowedSurfaces: ["chat"] };
    await renderCard();
    expect(screen.getByText("老师已经先把这道题完整解了一遍")).toBeTruthy();
    expect(screen.queryByText(/答案/)).toBeNull();
  });
});

describe("think card request", () => {
  it("never sends the plan to the card model", () => {
    const tutor = { role: "assistant", content: `${PLAN}你试过什么？` };
    const user = { role: "user", content: "我不会" };
    expect(cardRequest([tutor, user], user).previous).toBe("你试过什么？");
  });
});
