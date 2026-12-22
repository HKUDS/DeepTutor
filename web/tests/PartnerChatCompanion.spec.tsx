import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import PartnerChat from "@/components/partners/PartnerChat";

const mocks = vi.hoisted(() => ({
  getPartnerHistoryPage: vi.fn(),
  markCompanionUnreadCleared: vi.fn(),
  socketListeners: {} as Record<string, Array<(ev: unknown) => void>>,
}));

const stableT = (key: string) => key;
const stableScrollRef = { current: null };
const stableScrollToBottom = vi.fn();
const stableShouldAutoScrollRef = { current: true };

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: stableT }),
}));

vi.mock("next/dynamic", () => ({
  default: () =>
    function MockMarkdown({ content }: { content: string }) {
      return <div>{content}</div>;
    },
}));

vi.mock("@/lib/partners-api", () => ({
  archivePartnerSession: vi.fn(),
  branchPartnerSession: vi.fn(),
  deletePartnerSession: vi.fn(),
  deliveryErrorMessage: (code: string | null | undefined, t: (key: string) => string) =>
    code ? `err:${code}` : t("companion.deliveryError.generic"),
  getPartnerCommands: vi.fn().mockResolvedValue([]),
  getPartnerHistoryPage: mocks.getPartnerHistoryPage,
  getPartnerSessions: vi.fn().mockResolvedValue([]),
  resumePartnerSession: vi.fn(),
}));

vi.mock("@/hooks/useCompanionUnread", () => ({
  markCompanionUnreadCleared: mocks.markCompanionUnreadCleared,
}));

vi.mock("@/lib/reconnecting-websocket", () => ({
  ReconnectingWebSocket: class FakeRWS {
    onopen: (() => void) | null = null;
    onmessage: ((ev: { data: string }) => void) | null = null;
    onclose: (() => void) | null = null;
    readyState = 1;
    constructor() {
      mocks.socketListeners.instance = [
        (ev: unknown) => {
          this.onmessage?.({ data: JSON.stringify(ev) });
        },
      ];
    }
    start() {}
    stop() {}
    wake() {}
    send() {}
    close() {}
  },
}));

vi.mock("@/components/partners/ChannelIcon", () => ({
  default: ({ name }: { name: string }) => (
    <span data-testid={`channel-icon-${name}`}>{name}</span>
  ),
}));

vi.mock("@/components/partners/PartnerAvatar", () => ({
  default: ({ name }: { name: string }) => <span>{name}</span>,
}));

vi.mock("@/components/ui/AssistantActivity", () => ({
  default: () => null,
}));

vi.mock("@/components/ui/InlineFileCard", () => ({
  InlineFileCard: () => null,
  InlineFileCardProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  mergeGeneratedFiles: () => [],
  unlinkedGeneratedFiles: () => [],
}));

vi.mock("@/hooks/useAutoScroll", () => ({
  useAutoScroll: () => ({
    scrollRef: stableScrollRef,
    scrollToBottom: stableScrollToBottom,
    shouldAutoScrollRef: stableShouldAutoScrollRef,
  }),
}));

vi.mock("@/hooks/useDocumentTitle", () => ({
  useDocumentTitle: () => {},
}));

const SAMPLE_HISTORY = {
  messages: [
    {
      role: "user",
      content: "Hello from WeChat",
      channel: "weixin",
      timestamp: "2026-12-08T10:00:00Z",
    },
    {
      role: "assistant",
      content: "Reply via WeChat",
      channel: "weixin",
      timestamp: "2026-12-08T10:00:05Z",
    },
  ],
  has_more: false,
  next_before: null,
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.socketListeners = {};
  mocks.getPartnerHistoryPage.mockResolvedValue(SAMPLE_HISTORY);
  mocks.markCompanionUnreadCleared.mockResolvedValue(undefined);
});

afterEach(() => {
  cleanup();
});

it("shows IM channel badges and clears unread for companion partners", async () => {
  render(
    <PartnerChat
      partnerId="comp-1"
      partnerName="Buddy"
      sessionKey="companion:main"
      isCompanion={true}
    />,
  );

  await waitFor(() =>
    expect(screen.getByText("Hello from WeChat")).toBeInTheDocument(),
  );
  expect(screen.getAllByTestId("channel-icon-weixin").length).toBeGreaterThanOrEqual(2);
  expect(mocks.markCompanionUnreadCleared).toHaveBeenCalledWith("comp-1", "web");
});

it("hides companion IM channel badges and does not call markCompanionUnreadCleared for regular partners", async () => {
  render(
    <PartnerChat
      partnerId="reg-1"
      partnerName="Helper"
      sessionKey="web:s1"
      isCompanion={false}
    />,
  );

  await waitFor(() =>
    expect(screen.getByText("Hello from WeChat")).toBeInTheDocument(),
  );
  expect(screen.queryByTestId("channel-icon-weixin")).not.toBeInTheDocument();
  expect(mocks.markCompanionUnreadCleared).not.toHaveBeenCalled();
});
