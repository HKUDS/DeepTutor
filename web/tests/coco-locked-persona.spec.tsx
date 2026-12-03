import { act, render, renderHook, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { LockedPersonaChip, useLockedPersona } from "@/components/coco/chat/LockedPersona";
import { initI18n } from "@/i18n/init";

const auth = vi.hoisted(() => ({ learningPolicy: null as object | null }));
vi.mock("@/lib/auth", () => ({
  fetchAuthStatus: async () => ({ learning_policy: auth.learningPolicy }),
}));
initI18n("zh");

describe("locked persona", () => {
  it("is locked only on a learning account", async () => {
    auth.learningPolicy = null;
    const plain = renderHook(() => useLockedPersona());
    await act(async () => {});
    expect(plain.result.current).toBe(false);
    auth.learningPolicy = { allowedSurfaces: ["chat"] };
    const learner = renderHook(() => useLockedPersona());
    await act(async () => {});
    expect(learner.result.current).toBe(true);
  });

  it("shows the fixed persona with nothing to open", () => {
    render(<LockedPersonaChip />);
    const chip = screen.getByTestId("coco-locked-persona");
    expect(chip.textContent).toContain("teacher");
    expect(chip.querySelector("button")).toBeNull();
  });
});
