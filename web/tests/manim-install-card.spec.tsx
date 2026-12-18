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

test("restores an interrupted download and offers installation retry", async () => {
  let finishPoll!: (response: Response) => void;
  const statusPoll = new Promise<Response>((resolve) => { finishPoll = resolve; });
  apiFetch
    .mockImplementationOnce(async () => Response.json({ permission: "allowed", state: "installing" }))
    .mockReturnValueOnce(statusPoll)
    .mockImplementation(async (_url, options) => Response.json({
      permission: "allowed",
      state: options?.method === "POST" ? "ready" : "download_failed",
    }));

  const retry = vi.fn();
  render(<ManimInstallCard needTex onRetry={retry} />);
  expect((await screen.findByRole("button", { name: "Installing renderer…" }) as HTMLButtonElement).disabled).toBe(true);
  finishPoll(Response.json({ permission: "allowed", state: "download_failed" }));
  const retryInstall = await screen.findByRole("button", { name: "Retry installation" });
  expect(screen.getByText("The renderer download failed. Check the server’s network connection.")).toBeTruthy();
  fireEvent.click(retryInstall);
  expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
  expect(apiFetch.mock.calls.some(([, options]) => options?.method === "POST")).toBe(true);
  expect(retry).not.toHaveBeenCalled();
});

test("shows administrator guidance without an install button", async () => {
  apiFetch.mockImplementation(async () => Response.json({ permission: "admin", state: "" }));
  render(<ManimInstallCard needTex />);
  expect(await screen.findByText("Ask your administrator to install the renderer.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Install" })).toBeNull();
  expect(apiFetch).toHaveBeenCalledOnce();
});
