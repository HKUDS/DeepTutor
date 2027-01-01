import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import ConnectedAgents from "@/components/agents/ConnectedAgents";
import { initI18n } from "@/i18n/init";
import {
  connectSubagent,
  detectSubagents,
  disconnectSubagent,
  listSubagentConnections,
  type SubagentBackendInfo,
} from "@/lib/subagents-api";

vi.mock("next/navigation", () => ({ usePathname: () => "/agents" }));
vi.mock("@/lib/subagents-api", () => ({
  detectSubagents: vi.fn(),
  listSubagentConnections: vi.fn(),
  disconnectSubagent: vi.fn(),
  connectSubagent: vi.fn(),
}));

initI18n("en");

function backend(kind: string, available: boolean): SubagentBackendInfo {
  return { kind, display_name: kind, available, version: "", detail: "" };
}

const saved = { name: "Saved Codex", agent_kind: "codex", cwd: "/workspace/demo" };
const noRuntime = /No supported local agent or configured remote Hermes gateway is available/;

beforeEach(() => {
  vi.mocked(detectSubagents).mockResolvedValue([backend("codex", false)]);
  vi.mocked(listSubagentConnections).mockResolvedValue([saved]);
  vi.mocked(disconnectSubagent).mockResolvedValue(undefined);
});

it.each([
  { detected: [backend("codex", false)] },
  { detected: [] },
])("keeps saved connections visible and disconnectable without an available runtime ($detected)", async ({ detected }) => {
  vi.mocked(detectSubagents).mockResolvedValue(detected);
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  render(<ConnectedAgents />);

  expect(await screen.findByText(saved.name)).toBeInTheDocument();
  expect(screen.getByText("Unavailable")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Connect agent" })).not.toBeInTheDocument();
  const disconnect = screen.getByRole("button", { name: "Disconnect" });
  fireEvent.click(disconnect);
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining(saved.name));
  expect(disconnectSubagent).not.toHaveBeenCalled();

  confirm.mockReturnValue(true);
  vi.mocked(listSubagentConnections).mockResolvedValue([]);
  fireEvent.click(disconnect);
  await waitFor(() => expect(disconnectSubagent).toHaveBeenCalledExactlyOnceWith(saved.name));
  expect(await screen.findByText(noRuntime)).toBeInTheDocument();
  expect(screen.queryByText(saved.name)).not.toBeInTheDocument();
});

it("marks only the unavailable backend while allowing a new available connection", async () => {
  vi.mocked(detectSubagents).mockResolvedValue([
    backend("codex", false), backend("opencode", true),
  ]);
  vi.mocked(listSubagentConnections).mockResolvedValue([
    saved, { name: "Saved OpenCode", agent_kind: "opencode", cwd: "" },
  ]);
  render(<ConnectedAgents />);

  expect(await screen.findByText(saved.name)).toBeInTheDocument();
  expect(screen.getByText("Saved OpenCode")).toBeInTheDocument();
  expect(screen.getAllByText("Unavailable")).toHaveLength(1);
  expect(screen.getByText(saved.name).parentElement).toHaveTextContent("Unavailable");
  expect(screen.getByRole("button", { name: "Connect agent" })).toBeEnabled();
  expect(screen.getAllByRole("button", { name: "Disconnect" })).toHaveLength(2);
});

it("preserves the ordinary setup prompt when there are neither connections nor runtimes", async () => {
  vi.mocked(listSubagentConnections).mockResolvedValue([]);
  render(<ConnectedAgents />);
  expect(await screen.findByText(noRuntime)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Connect agent" })).not.toBeInTheDocument();
});

it("preserves the empty connection state when an available runtime can be connected", async () => {
  vi.mocked(detectSubagents).mockResolvedValue([backend("codex", true)]);
  vi.mocked(listSubagentConnections).mockResolvedValue([]);
  render(<ConnectedAgents />);
  expect(await screen.findByText(/No agents connected yet/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Connect agent" })).toBeEnabled();
});

it("keeps the saved connection on detection failure, shows unknown availability and recovers on retry", async () => {
  vi.mocked(detectSubagents).mockRejectedValueOnce(new Error("Detection failed"));
  render(<ConnectedAgents />);
  expect(await screen.findByText(saved.name)).toBeInTheDocument();
  expect(screen.getByText("Unknown")).toBeInTheDocument();
  expect(screen.queryByText("Unavailable")).not.toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Could not load the list");
  expect(screen.getByRole("button", { name: "Disconnect" })).toBeEnabled();
  expect(screen.queryByRole("button", { name: "Connect agent" })).not.toBeInTheDocument();

  vi.mocked(detectSubagents).mockResolvedValue([backend("codex", true)]);
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText(saved.name)).toBeInTheDocument();
  expect(screen.queryByText("Unknown")).not.toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Connect agent" })).toBeEnabled();
});

it("does not present a false empty list or offer connection creation when loading connections fails", async () => {
  vi.mocked(detectSubagents).mockResolvedValue([backend("codex", true)]);
  vi.mocked(listSubagentConnections).mockRejectedValueOnce(new Error("List failed"));
  render(<ConnectedAgents />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the list");
  expect(screen.queryByText(/No agents connected yet/)).not.toBeInTheDocument();
  expect(screen.queryByText(noRuntime)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Connect agent" })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText(saved.name)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Connect agent" })).toBeEnabled();
});

it("keeps an unavailable saved connection actionable when disconnect fails", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(disconnectSubagent).mockRejectedValueOnce(new Error("Disconnect failed"));
  render(<ConnectedAgents />);
  fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Action failed");
  expect(screen.getByText(saved.name)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Disconnect" })).toBeEnabled();
});

// Strict Mode deliberately re-runs the mount effect. The older probe cannot
// overwrite the newer completed pair of responses.
it("ignores an older availability and connection response", async () => {
  let finishDetection!: (value: SubagentBackendInfo[]) => void;
  let finishConnections!: (value: typeof saved[]) => void;
  vi.mocked(detectSubagents).mockImplementationOnce(() => new Promise(resolve => {
    finishDetection = resolve;
  }));
  vi.mocked(listSubagentConnections).mockImplementationOnce(() => new Promise(resolve => {
    finishConnections = resolve;
  }));
  render(<StrictMode><ConnectedAgents /></StrictMode>);
  expect(await screen.findByText(saved.name)).toBeInTheDocument();
  await act(async () => {
    finishDetection([backend("codex", true)]);
    finishConnections([]);
  });
  expect(screen.getByText(saved.name)).toBeInTheDocument();
  expect(screen.getByText("Unavailable")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Connect agent" })).not.toBeInTheDocument();
});

it.each(["offline", "list error"] as const)("prevents new connections during a disconnect refresh (%s)", async (result) => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(detectSubagents).mockResolvedValue([backend("codex", true)]);
  let finishDisconnect!: () => void;
  vi.mocked(disconnectSubagent).mockImplementationOnce(() => new Promise(resolve => {
    finishDisconnect = () => resolve();
  }));
  render(<ConnectedAgents />);
  fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
  const connect = screen.getByRole("button", { name: "Connect agent" });
  expect(connect).toBeDisabled();
  fireEvent.click(connect);
  expect(screen.queryByRole("heading", { name: "Connect an agent" })).not.toBeInTheDocument();

  if (result === "offline") {
    vi.mocked(detectSubagents).mockResolvedValue([backend("codex", false)]);
    vi.mocked(listSubagentConnections).mockResolvedValue([]);
  } else {
    vi.mocked(listSubagentConnections).mockRejectedValue(new Error("List failed"));
  }
  await act(async () => finishDisconnect());
  if (result === "offline") expect(await screen.findByText(noRuntime)).toBeInTheDocument();
  else expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the list");
  expect(screen.queryByRole("heading", { name: "Connect an agent" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Connect agent" })).not.toBeInTheDocument();
  expect(connectSubagent).not.toHaveBeenCalled();
});

it("reopens the connect form with only currently available runtimes after a refresh", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(detectSubagents).mockResolvedValue([backend("codex", true)]);
  let finishDisconnect!: () => void;
  vi.mocked(disconnectSubagent).mockImplementationOnce(() => new Promise(resolve => {
    finishDisconnect = () => resolve();
  }));
  render(<ConnectedAgents />);
  fireEvent.click(await screen.findByRole("button", { name: "Connect agent" }));
  expect(screen.getByRole("heading", { name: "Connect an agent" })).toBeInTheDocument();
  // The existing form is not allowed to keep a stale runtime selection during
  // a confirmed mutation, even if another control starts it via the keyboard.
  fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  expect(screen.queryByRole("heading", { name: "Connect an agent" })).not.toBeInTheDocument();
  vi.mocked(detectSubagents).mockResolvedValue([backend("opencode", true)]);
  vi.mocked(listSubagentConnections).mockResolvedValue([]);
  await act(async () => finishDisconnect());
  expect(await screen.findByText(/No agents connected yet/)).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Connect an agent" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Connect agent" }));
  expect(screen.getByRole("button", { name: "opencode" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "codex" })).not.toBeInTheDocument();
  fireEvent.change(screen.getByPlaceholderText("e.g. My coding agent"), { target: { value: "New agent" } });
  vi.mocked(connectSubagent).mockResolvedValue({ name: "New agent", agent_kind: "opencode", cwd: "" });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));
  await waitFor(() => expect(connectSubagent).toHaveBeenCalledExactlyOnceWith({ name: "New agent", agent_kind: "opencode", cwd: "" }));
});
