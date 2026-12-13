import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { MobileQrPairingSection } from "../features/settings/components/MobileQrPairingSection";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(() => {
  vi.restoreAllMocks();
});

describe("MobileQrPairingSection", () => {
  it("generates a 60s QR code, renders SVG, lists devices, and revokes a device", async () => {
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
            qr_payload: {
              v: 1,
              endpoint: "https://my-mac.tail1234.ts.net",
              pair_code: "nonce-1234567890abcdef",
              server_fp: "b".repeat(64),
              expires_at: 1700000060,
            },
            qr_svg: "<svg data-testid='qr'><path d='M0 0h1v1z'/></svg>",
          }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<MobileQrPairingSection defaultEndpoint="https://my-mac.tail1234.ts.net" />);

    await waitFor(() => {
      expect(screen.getByText("iPad Pro")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Generate 60s QR code"));
    await waitFor(() => {
      expect(screen.getByRole("img", { name: "Mobile pairing QR code" })).toBeInTheDocument();
      expect(screen.getByText(/nonce-1234567890abcdef/)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Revoke"));
    await waitFor(() => {
      expect(screen.getByText("No paired mobile devices yet.")).toBeInTheDocument();
    });
  });
});
