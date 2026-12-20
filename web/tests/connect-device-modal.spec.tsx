import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ConnectDeviceModal } from "@/components/connect/ConnectDeviceModal";

const stableT = (key: string, opts?: Record<string, unknown>) =>
  opts && "seconds" in opts ? `${key} (${opts.seconds}s)` : key;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: stableT }),
}));

vi.mock("@/lib/auth", () => ({
  fetchAuthStatus: vi.fn(async () => ({ enabled: true, authenticated: true })),
}));

afterEach(() => {
  vi.restoreAllMocks();
});

describe("ConnectDeviceModal", () => {
  it("auto-generates a 60s QR without admin network calls, hides troubleshooting by default, and revokes devices", async () => {
    let devices = [
      {
        device_id: "dev_1",
        device_name: "iPad Pro",
        device_pubkey_jkt: "a".repeat(64),
        endpoint: "https://my-mac.tail1234.ts.net",
        paired_at: 1700000000,
      },
    ];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/api/auth/qr-pairing/endpoints")) {
        return new Response(
          JSON.stringify({
            ok: true,
            recommended_endpoint: "http://172.16.235.167:3782",
            frontend_port: 3782,
            candidates: [
              {
                origin: "http://172.16.235.167:3782",
                kind: "lan_en0",
                label: "Wi-Fi LAN (en0)",
                secure_context: {
                  endpoint: "http://172.16.235.167:3782",
                  is_secure_context: false,
                  crypto_subtle_ready: false,
                  microphone_ready: false,
                  tailscale_https: false,
                  transport: "http_lan",
                  warning: "Plain HTTP LAN origins do not provide a browser Secure Context.",
                },
              },
            ],
            tailscale: { running: false, dns_name: "", ipv4: "" },
            wifi_en0_ip: "172.16.235.167",
            tun_hijack_detected: true,
            rejected_tun_ips: ["198.18.0.1"],
            secure_context: {
              endpoint: "http://172.16.235.167:3782",
              is_secure_context: false,
              crypto_subtle_ready: false,
              microphone_ready: false,
              tailscale_https: false,
              transport: "http_lan",
              warning: "Plain HTTP LAN origins do not provide a browser Secure Context.",
            },
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/auth/qr-pairing/devices/dev_1/revoke") && init?.method === "POST") {
        devices = [];
        return new Response(JSON.stringify({ ok: true, device_id: "dev_1", revoked: true }), {
          status: 200,
        });
      }
      if (url.includes("/api/auth/qr-pairing/devices")) {
        return new Response(JSON.stringify({ ok: true, devices }), { status: 200 });
      }
      if (url.includes("/api/auth/qr-pairing") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            ok: true,
            pairing_url: "http://172.16.235.167:3782/pair?code=nonce-1234567890abcdef",
            qr_payload: {
              v: 1,
              endpoint: "http://172.16.235.167:3782",
              pair_code: "nonce-1234567890abcdef",
              server_fp: "b".repeat(64),
              expires_at: Math.floor(Date.now() / 1000) + 60,
            },
            qr_svg: "<svg data-testid='qr'><path d='M0 0h1v1z'/></svg>",
            secure_context: {
              endpoint: "http://172.16.235.167:3782",
              is_secure_context: false,
              crypto_subtle_ready: false,
              microphone_ready: false,
              tailscale_https: false,
              transport: "http_lan",
              warning: "Plain HTTP LAN origins do not provide a browser Secure Context.",
            },
          }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<ConnectDeviceModal isOpen onClose={vi.fn()} defaultEndpoint="http://localhost:8001" />);

    await waitFor(() => {
      expect(screen.getByRole("img", { name: "Mobile pairing QR code" })).toBeInTheDocument();
      expect(screen.getByText("iPad Pro")).toBeInTheDocument();
    });

    // Never calls admin-gated /api/settings/network
    const calledNetworkSettings = fetchMock.mock.calls.some(([url]) =>
      String(url).includes("/api/settings/network"),
    );
    expect(calledNetworkSettings).toBe(false);

    // Fake-IP & gateway tuning remain folded under Advanced by default
    expect(screen.queryByTestId("connect-advanced-panel")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("toggle-connect-advanced"));
    expect(screen.getByTestId("connect-advanced-panel")).toBeInTheDocument();
    expect(screen.getByText(/Excluded VPN TUN Fake-IP address/)).toBeInTheDocument();
    expect(screen.getByText("Public device sign-in link")).toBeInTheDocument();

    // Revoke paired device in 1 click
    fireEvent.click(screen.getByText("Revoke"));
    await waitFor(() => {
      expect(screen.getByText("No paired mobile devices yet.")).toBeInTheDocument();
    });
  });
});
