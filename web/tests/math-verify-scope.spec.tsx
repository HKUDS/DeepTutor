import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import {
  MathVerifyAction,
  MathVerifyScope,
  MathVerifySummary,
} from "@/features/chat/messages/MathVerifyScope";
import { useMathVerifyContext } from "@/components/common/MathVerifyBadge";
import type { MathVerifyRecord } from "@/lib/math-verify-types";

const mocks = vi.hoisted(() => ({ useMathVerify: vi.fn() }));
vi.mock("@/features/chat/messages/useMathVerify", () => ({
  useMathVerify: mocks.useMathVerify,
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const record = {
  status: "done",
  summary: { valid: 1, invalid: 0, undecidable: 0, unchecked: 0 },
  items: [],
} as unknown as MathVerifyRecord;
const triggerVerify = vi.fn();
const state = {
  record,
  isPolling: false,
  isTriggering: false,
  pollingPaused: false,
  moduleUnavailable: false,
  showUndecidable: true,
  triggerVerify,
  resumePolling: vi.fn(),
};

function Badges() {
  return <output>{useMathVerifyContext()?.record?.status ?? "none"}</output>;
}

const view = (isStreaming = false) => (
  <MathVerifyScope sessionId="session" messageId={7} isStreaming={isStreaming}>
    <Badges />
    <MathVerifyAction />
    <MathVerifySummary />
  </MathVerifyScope>
);

beforeEach(() => vi.clearAllMocks());

it("shares one verification between the badges and the action row", () => {
  mocks.useMathVerify.mockReturnValue(state);
  render(view());
  expect(mocks.useMathVerify).toHaveBeenCalledTimes(1);
  expect(mocks.useMathVerify).toHaveBeenCalledWith("session", 7, undefined);
  expect(screen.getByRole("status")).toHaveTextContent("done");
  fireEvent.click(
    screen.getByRole("button", { name: "mathVerify.reverifyButton" }),
  );
  expect(triggerVerify).toHaveBeenCalledTimes(1);
});

it("does not verify a reply that is still streaming", () => {
  mocks.useMathVerify.mockReturnValue(state);
  render(view(true));
  expect(mocks.useMathVerify).toHaveBeenCalledWith(null, 7, undefined);
  expect(screen.getByRole("status")).toHaveTextContent("none");
});

it("offers no action when the module is not installed", () => {
  mocks.useMathVerify.mockReturnValue({
    ...state,
    record: null,
    moduleUnavailable: true,
  });
  render(view());
  expect(screen.queryByRole("button")).toBeNull();
});
