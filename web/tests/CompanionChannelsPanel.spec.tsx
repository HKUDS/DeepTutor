import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import CompanionChannelsPanel from "@/components/partners/CompanionChannelsPanel";

const api = vi.hoisted(() => ({
  getChannels: vi.fn(),
  updatePrimary: vi.fn(),
  unbind: vi.fn(),
  testDelivery: vi.fn(),
  updatePartner: vi.fn(),
  getPartner: vi.fn(),
  dismissFailures: vi.fn(),
}));

vi.mock("@/lib/partners-api", () => ({
  getCompanionChannels: api.getChannels,
  updateCompanionPrimaryChannel: api.updatePrimary,
  unbindCompanionChannel: api.unbind,
  sendCompanionTestDelivery: api.testDelivery,
  updatePartner: api.updatePartner,
  getPartner: api.getPartner,
  dismissCompanionFailures: api.dismissFailures,
  deliveryErrorMessage: (code: string | null | undefined, t: (key: string) => string) =>
    code === "weixin_context_token_missing"
      ? t("companion.deliveryError.weixinContextTokenMissing")
      : t("companion.deliveryError.generic"),
}));

vi.mock("@/components/partners/WeixinQrLogin", () => ({
  default: () => <div data-testid="weixin-qr-stub">WeixinQrLogin</div>,
}));

vi.mock("@/components/partners/ChannelOnboardingPanel", () => ({
  default: () => <div data-testid="feishu-onboarding-stub">ChannelOnboardingPanel</div>,
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const BASE_SUMMARY = {
  partner_id: "comp-1",
  primary_channel: "weixin" as const,
  disturbance_cap: 5,
  channels: {
    weixin: {
      bound: true,
      enabled: true,
      running: true,
      recipient_masked: "wx12…8900",
      has_recipient: true,
      proactive_ready: false,
      needs_activation_message: true,
      session_expired: false,
      setup: {},
    },
    feishu: {
      bound: true,
      enabled: true,
      running: true,
      recipient_masked: "ou_1…9999",
      has_recipient: true,
      proactive_ready: true,
      needs_activation_message: false,
      session_expired: false,
      setup: {},
    },
  },
  recent_failures: [
    {
      message_id: "pro_fail_1",
      target_channel: "weixin",
      status: "failed" as const,
      error_code: "weixin_context_token_missing",
    },
  ],
  recent_logs: [
    {
      message_id: "pro_fail_1",
      target_channel: "weixin",
      status: "failed" as const,
      error_code: "weixin_context_token_missing",
    },
    {
      message_id: "pro_ok_1",
      target_channel: "feishu",
      status: "delivered" as const,
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  api.getChannels.mockResolvedValue(BASE_SUMMARY);
  api.dismissFailures.mockResolvedValue({ ok: true, dismissed_at: "2026-12-08T12:00:00Z" });
  api.updatePrimary.mockResolvedValue({
    ...BASE_SUMMARY,
    primary_channel: "feishu",
  });
  api.unbind.mockResolvedValue({
    ok: true,
    ...BASE_SUMMARY,
    primary_channel: "feishu",
    channels: {
      ...BASE_SUMMARY.channels,
      weixin: {
        ...BASE_SUMMARY.channels.weixin,
        bound: false,
        enabled: false,
        recipient_masked: "",
        needs_activation_message: false,
      },
    },
  });
});

afterEach(() => {
  cleanup();
});

it("hides QR onboarding when bound, places WeChat/Feishu on top and failures at bottom, and confirms unbind", async () => {
  const onToast = vi.fn();
  render(<CompanionChannelsPanel partnerId="comp-1" onToast={onToast} />);

  // WeChat activation banner and recent failure alert render.
  expect(
    await screen.findByText("companion.channels.weixinActivationHint"),
  ).toBeInTheDocument();
  expect(
    screen.getByText("companion.channels.recentFailureTitle"),
  ).toBeInTheDocument();

  // Bound channels hide QR onboarding panels.
  expect(screen.queryByTestId("weixin-qr-stub")).not.toBeInTheDocument();
  expect(screen.queryByTestId("feishu-onboarding-stub")).not.toBeInTheDocument();

  // Layout order: WeChat & Feishu at top -> settings -> recent failures at bottom.
  const wxCard = screen.getByTestId("companion-channel-weixin");
  const fsCard = screen.getByTestId("companion-channel-feishu");
  const settingsCard = screen.getByTestId("companion-delivery-settings");
  const failuresCard = screen.getByTestId("companion-recent-failures");
  expect(wxCard.compareDocumentPosition(fsCard) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(fsCard.compareDocumentPosition(settingsCard) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(settingsCard.compareDocumentPosition(failuresCard) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

  // Switch primary channel to Feishu.
  fireEvent.click(screen.getByRole("button", { name: "companion.channels.setPrimary" }));
  await waitFor(() =>
    expect(api.updatePrimary).toHaveBeenCalledWith("comp-1", {
      primary_channel: "feishu",
    }),
  );

  // Two-step unbind confirmation.
  const unbindButtons = screen.getAllByRole("button", {
    name: "companion.channels.unbind",
  });
  fireEvent.click(unbindButtons[0]);
  fireEvent.click(
    screen.getByRole("button", { name: "companion.channels.confirmUnbind" }),
  );
  await waitFor(() => expect(api.unbind).toHaveBeenCalledWith("comp-1", "weixin"));

  // Once WeChat is unbound, its QR login panel reappears.
  expect(await screen.findByTestId("weixin-qr-stub")).toBeInTheDocument();

  // Dismissing active failure alert calls backend and hides alert.
  fireEvent.click(
    screen.getByRole("button", { name: "companion.channels.dismissAlert" }),
  );
  await waitFor(() => expect(api.dismissFailures).toHaveBeenCalledWith("comp-1"));
  expect(screen.queryByTestId("companion-recent-failures")).not.toBeInTheDocument();

  // Delivery history drawer starts collapsed and expands on click.
  expect(screen.queryByText("companion.channels.statusDelivered")).not.toBeInTheDocument();
  fireEvent.click(
    screen.getByRole("button", { name: /companion\.channels\.deliveryHistoryToggle/ }),
  );
  expect(screen.getByText("companion.channels.statusDelivered")).toBeInTheDocument();
});

it("manual Feishu save keeps the other bound channels", async () => {
  api.getChannels.mockResolvedValue({
    ...BASE_SUMMARY,
    channels: {
      ...BASE_SUMMARY.channels,
      feishu: {
        ...BASE_SUMMARY.channels.feishu,
        bound: false,
        enabled: false,
        running: false,
        recipient_masked: "",
        has_recipient: false,
        proactive_ready: false,
      },
    },
  });
  const weixin = { enabled: true, token: "wx-raw-token", allow_from: ["*"] };
  api.getPartner.mockResolvedValue({
    id: "comp-1",
    channels: { weixin },
  });
  api.updatePartner.mockResolvedValue({ id: "comp-1" });

  const onToast = vi.fn();
  const { container } = render(
    <CompanionChannelsPanel partnerId="comp-1" onToast={onToast} />,
  );

  fireEvent.click(
    await screen.findByRole("button", {
      name: "companion.channels.feishuManualToggle",
    }),
  );
  fireEvent.change(
    screen.getByPlaceholderText("companion.channels.feishuAppIdPlaceholder"),
    {
      target: { value: " cli_manual " },
    },
  );
  fireEvent.change(container.querySelector('input[type="password"]')!, {
    target: { value: "sec_manual" },
  });
  fireEvent.change(
    screen.getByPlaceholderText("companion.channels.feishuOpenIdPlaceholder"),
    {
      target: { value: "ou_manual" },
    },
  );
  fireEvent.submit(
    screen
      .getByPlaceholderText("companion.channels.feishuOpenIdPlaceholder")
      .closest("form")!,
  );

  await waitFor(() => expect(api.updatePartner).toHaveBeenCalledTimes(1));
  expect(api.updatePartner).toHaveBeenCalledWith("comp-1", {
    channels: {
      weixin,
      feishu: {
        enabled: true,
        app_id: "cli_manual",
        app_secret: "sec_manual",
        allow_from: ["ou_manual"],
        recipient_id: "ou_manual",
      },
    },
  });
  expect(api.getPartner).toHaveBeenCalledWith("comp-1", { includeSecrets: true });
  await waitFor(() =>
    expect(onToast).toHaveBeenCalledWith("companion.channels.feishuSaved"),
  );
});

it("shows Feishu connection error status instead of Connected when credentials are invalid and surfaces test-delivery failure", async () => {
  api.getChannels.mockResolvedValue({
    ...BASE_SUMMARY,
    channels: {
      ...BASE_SUMMARY.channels,
      feishu: {
        ...BASE_SUMMARY.channels.feishu,
        bound: true,
        running: false,
        connection_status: "error",
        error_message: "app_id is invalid",
        proactive_ready: false,
        needs_activation_message: false,
      },
    },
  });
  api.testDelivery.mockResolvedValue({
    ok: true,
    status: "failed_fallback_web",
    message_id: "pro_fail_1",
    channel: "weixin",
    im_delivered: false,
    error_code: "weixin_context_token_missing",
    error_message: "missing ctx",
    retry_count: 0,
  });

  const onToast = vi.fn();
  render(<CompanionChannelsPanel partnerId="comp-1" onToast={onToast} />);

  const feishuCard = await screen.findByTestId("companion-channel-feishu");
  expect(feishuCard).toHaveTextContent("companion.channels.errorBadge");
  expect(feishuCard).toHaveTextContent("app_id is invalid");
  expect(feishuCard).not.toHaveTextContent("companion.channels.boundBadge");

  fireEvent.click(
    screen.getByRole("button", { name: "companion.channels.testButton" }),
  );
  await waitFor(() =>
    expect(onToast).toHaveBeenCalledWith(
      "companion.deliveryError.weixinContextTokenMissing",
    ),
  );
});
