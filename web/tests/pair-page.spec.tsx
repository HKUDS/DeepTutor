import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const navMocks = vi.hoisted(() => ({
  replace: vi.fn(),
  codeParam: "pair-code-1234567890abcdef",
  nextParam: "/chat",
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: navMocks.replace }),
  useSearchParams: () => ({
    get: (key: string) => {
      if (key === "code") return navMocks.codeParam;
      if (key === "next") return navMocks.nextParam;
      return null;
    },
  }),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

import PairPage from "../app/pair/page";

describe("/pair mobile QR redemption page", () => {
  beforeEach(() => {
    navMocks.replace.mockReset();
    navMocks.codeParam = "pair-code-1234567890abcdef";
    navMocks.nextParam = "/chat";
    vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("handles missing crypto.subtle on HTTP LAN with a clear Tailscale/HTTPS remediation notice and manual redeem", async () => {
    vi.stubGlobal("isSecureContext", false);
    vi.stubGlobal("crypto", {
      getRandomValues: (arr: Uint8Array) => {
        arr.fill(0xcd);
        return arr;
      },
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/api/auth/qr-pairing/redeem") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        expect(body.pair_code).toBe("pair-code-1234567890abcdef");
        expect(body.device_pubkey).toMatch(/^http-lan-ephemeral:/);
        return new Response(
          JSON.stringify({
            ok: true,
            device: { device_id: "qrdev_1", device_name: "Mobile Browser", endpoint: "http://172.16.235.167:3782" },
            access_token: "tok",
            token_type: "bearer",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/auth/status")) {
        return new Response(JSON.stringify({ enabled: true, authenticated: true }), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PairPage />);

    expect(
      await screen.findByText("Plain HTTP LAN origin: voice & WebCrypto limited"),
    ).toBeInTheDocument();
    expect(screen.getByText(/crypto\.subtle and microphone getUserMedia/)).toBeInTheDocument();

    // Does not auto-redeem without confirmation on plain HTTP LAN
    expect(
      fetchMock.mock.calls.some(([u]) => String(u).includes("/api/auth/qr-pairing/redeem")),
    ).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Pair over HTTP LAN (no voice mic)" }));

    await waitFor(() => {
      expect(navMocks.replace).toHaveBeenCalledWith("/chat");
    });
  });

  it("auto-redeems with WebCrypto P-256 key when HTTPS Secure Context is active", async () => {
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal("crypto", {
      subtle: {
        generateKey: vi.fn().mockResolvedValue({ publicKey: {} }),
        exportKey: vi.fn().mockResolvedValue(new Uint8Array(32).fill(7).buffer),
      },
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/api/auth/qr-pairing/redeem") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        expect(body.device_pubkey).toMatch(/^p256-spki:/);
        return new Response(
          JSON.stringify({
            ok: true,
            device: { device_id: "qrdev_2", device_name: "Mobile Browser", endpoint: "https://mac.tail1234.ts.net" },
            access_token: "tok",
            token_type: "bearer",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/auth/status")) {
        return new Response(JSON.stringify({ enabled: true, authenticated: true }), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PairPage />);

    expect(
      await screen.findByText(
        "HTTPS Secure Context active: WebCrypto device binding and microphone voice access are available.",
      ),
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(navMocks.replace).toHaveBeenCalledWith("/chat");
    });
  });
});
