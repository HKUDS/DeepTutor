import { apiFetch, apiUrl } from "@/lib/api";
import {
  broadcastAuthBoundary,
  fetchAuthStatus,
  invalidateAuthStatusCache,
} from "@/lib/auth";

export interface SessionHandoff {
  code: string;
  handoff_url: string;
  expires_at: number;
  expires_in: number;
}

export interface SecureContextStatus {
  endpoint: string;
  is_secure_context: boolean;
  crypto_subtle_ready: boolean;
  microphone_ready: boolean;
  tailscale_https: boolean;
  transport: string;
  warning: string;
}

export interface QrPairingCandidate {
  origin: string;
  kind: string;
  label: string;
  secure_context: SecureContextStatus;
}

export interface QrPairingDiscovery {
  recommended_endpoint: string;
  frontend_port: number;
  candidates: QrPairingCandidate[];
  tailscale: {
    running: boolean;
    dns_name: string;
    ip?: string;
    ipv4?: string;
  };
  wifi_en0_ip: string;
  tun_hijack_detected: boolean;
  rejected_tun_ips: string[];
  secure_context: SecureContextStatus;
}

export interface QrPairingRedeemResult {
  ok: boolean;
  device: {
    device_id: string;
    device_name: string;
    endpoint: string;
  };
  access_token: string;
  token_type: string;
}

export interface BrowserPairingKeyResult {
  devicePubkey: string;
  cryptoSubtleAvailable: boolean;
  isSecureContext: boolean;
}

export async function finalizeAuthBoundarySession(): Promise<void> {
  // Completing a handoff or QR pairing replaces the session cookie. The current
  // tab and other tabs still hold the previous principal, cached auth status,
  // drafts and navigation caches; reset them before the SPA navigation.
  invalidateAuthStatusCache();
  broadcastAuthBoundary();
  await fetchAuthStatus();
}

export async function createSessionHandoff(
  publicOrigin: string,
): Promise<SessionHandoff> {
  const response = await apiFetch(apiUrl("/api/auth/session-handoff"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ public_origin: publicOrigin }),
    skipAuthRedirect: true,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(String(body.detail ?? "Could not create pairing link"));
  }
  return body as SessionHandoff;
}

export async function exchangeSessionHandoff(code: string): Promise<string> {
  const response = await apiFetch(apiUrl("/api/auth/session-handoff/exchange"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code }),
    skipAuthRedirect: true,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(String(body.detail ?? "Pairing code is invalid"));
  }
  return String(body.ticket);
}

export async function completeSessionHandoff(ticket: string): Promise<void> {
  const response = await apiFetch(apiUrl("/api/auth/session-handoff/complete"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ticket }),
    skipAuthRedirect: true,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(String(body.detail ?? "Pairing could not be completed"));
  }
  await finalizeAuthBoundarySession();
}

export async function fetchQrPairingEndpoints(): Promise<QrPairingDiscovery | null> {
  try {
    const response = await apiFetch(apiUrl("/api/auth/qr-pairing/endpoints"));
    if (!response.ok) return null;
    const body = (await response.json()) as QrPairingDiscovery & { ok?: boolean };
    return body;
  } catch {
    return null;
  }
}

export async function redeemQrPairing(
  pairCode: string,
  devicePubkey: string,
  deviceName = "",
): Promise<QrPairingRedeemResult> {
  const response = await apiFetch(apiUrl("/api/auth/qr-pairing/redeem"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      pair_code: pairCode,
      device_pubkey: devicePubkey,
      device_name: deviceName,
    }),
    skipAuthRedirect: true,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(
      String(body.detail ?? "Pairing code is invalid, expired, or already used."),
    );
  }
  await finalizeAuthBoundarySession();
  return body as QrPairingRedeemResult;
}

function bytesToBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function fallbackRandomHex(byteCount: number): string {
  const bytes = new Uint8Array(byteCount);
  if (typeof globalThis.crypto?.getRandomValues === "function") {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < byteCount; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export async function generateBrowserPairingKey(): Promise<BrowserPairingKeyResult> {
  const isSecureContext =
    typeof window !== "undefined" ? Boolean(window.isSecureContext) : false;
  const subtle = globalThis.crypto?.subtle;
  if (isSecureContext && subtle) {
    try {
      const pair = await subtle.generateKey(
        { name: "ECDSA", namedCurve: "P-256" },
        false,
        ["sign", "verify"],
      );
      const spki = await subtle.exportKey("spki", pair.publicKey);
      return {
        devicePubkey: `p256-spki:${bytesToBase64Url(new Uint8Array(spki))}`,
        cryptoSubtleAvailable: true,
        isSecureContext: true,
      };
    } catch {
      // Fall through to ephemeral fallback key if WebCrypto refuses in a restricted webview.
    }
  }
  return {
    devicePubkey: `http-lan-ephemeral:${fallbackRandomHex(24)}`,
    cryptoSubtleAvailable: false,
    isSecureContext,
  };
}

export function evaluateEndpointSecureContext(endpoint: string): SecureContextStatus {
  const raw = endpoint.trim();
  if (!raw) {
    return {
      endpoint: "",
      is_secure_context: false,
      crypto_subtle_ready: false,
      microphone_ready: false,
      tailscale_https: false,
      transport: "none",
      warning: "Enter a reachable gateway URL before generating a pairing code.",
    };
  }
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    return {
      endpoint: raw,
      is_secure_context: false,
      crypto_subtle_ready: false,
      microphone_ready: false,
      tailscale_https: false,
      transport: "invalid",
      warning: "Invalid endpoint URL.",
    };
  }
  const host = parsed.hostname.toLowerCase();
  const isTun = /^198\.(18|19)\.\d{1,3}\.\d{1,3}$/.test(host);
  if (isTun) {
    return {
      endpoint: raw,
      is_secure_context: false,
      crypto_subtle_ready: false,
      microphone_ready: false,
      tailscale_https: false,
      transport: "tun_fake_ip",
      warning:
        "198.18.0.0/15 is a local VPN TUN Fake-IP address and is unreachable from mobile.",
    };
  }
  if (parsed.protocol === "https:") {
    return {
      endpoint: raw,
      is_secure_context: true,
      crypto_subtle_ready: true,
      microphone_ready: true,
      tailscale_https: host.endsWith(".ts.net"),
      transport: "https",
      warning: "",
    };
  }
  if (host === "localhost" || host === "127.0.0.1" || host === "::1" || host === "[::1]") {
    return {
      endpoint: raw,
      is_secure_context: true,
      crypto_subtle_ready: true,
      microphone_ready: true,
      tailscale_https: false,
      transport: "loopback",
      warning: "Loopback addresses only work on this machine, not on a mobile device.",
    };
  }
  return {
    endpoint: raw,
    is_secure_context: false,
    crypto_subtle_ready: false,
    microphone_ready: false,
    tailscale_https: false,
    transport: "http_lan",
    warning:
      "Plain HTTP LAN origins do not provide a browser Secure Context: mobile crypto.subtle and microphone getUserMedia require HTTPS (Tailscale *.ts.net or tunnel).",
  };
}
