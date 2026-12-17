/** @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { ManimInstallCard } from "@/features/chat/messages/ManimInstallCard";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ apiFetch }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (text: string) => text }) }));
afterEach(() => {
  cleanup();
  apiFetch.mockReset();
});

test("keeps the error text during installation and retries only on click", async () => {
  let resolveInstall!: (response: Response) => void;
  const pending = new Promise<Response>((resolve) => { resolveInstall = resolve; });
  apiFetch.mockImplementation(async (_url, options) => {
    if (options?.method === "POST") return pending;
    return Response.json({ permission: "allowed", state: "" });
  });

  const retry = vi.fn();
  render(<ManimInstallCard needTex={false} onRetry={retry} />);
  fireEvent.click(await screen.findByRole("button", { name: "Install" }));
  expect((screen.getByRole("button", { name: "Installing renderer…" }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText("Math animation requires the renderer component.")).toBeTruthy();
  resolveInstall(Response.json({ permission: "allowed", state: "ready" }));
  const retryButton = await screen.findByRole("button", { name: "Retry" });
  expect(screen.getByText("Dependencies installed. Click Retry to generate the animation again.")).toBeTruthy();
  expect(retry).not.toHaveBeenCalled();
  fireEvent.click(retryButton);
  expect(retry).toHaveBeenCalledOnce();
});

test("shows that the renderer status is loading until Install is available", async () => {
  let resolveStatus!: (response: Response) => void;
  apiFetch.mockReturnValue(new Promise<Response>((resolve) => { resolveStatus = resolve; }));

  render(<ManimInstallCard needTex={false} />);
  expect((screen.getByRole("button", { name: "Checking…" }) as HTMLButtonElement).disabled).toBe(true);
  resolveStatus(Response.json({ permission: "allowed", state: "" }));
  expect((await screen.findByRole("button", { name: "Install" }) as HTMLButtonElement).disabled).toBe(false);
});
