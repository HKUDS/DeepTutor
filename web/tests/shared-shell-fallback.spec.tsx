import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";

import ShellLayout from "@/app/(shell)/layout";

const { pending, PassThrough } = vi.hoisted(() => ({
  pending: new Promise<never>(() => {}),
  PassThrough: ({ children }: { children: ReactNode }) => children,
}));

vi.mock("@/components/access/CapabilityAccessContext", () => ({
  CapabilityAccessProvider: PassThrough,
}));
vi.mock("@/components/workspaces/WorkspaceRuntimeBoundary", () => ({
  WorkspaceRuntimeBoundary: PassThrough,
}));
vi.mock("@/features/calendar/components/CalendarRuntime", () => ({ default: PassThrough }));
vi.mock("@/features/chat", () => ({ ChatRuntimeProvider: PassThrough }));
vi.mock("@/context/ReadingContext", () => ({ ReadingProvider: PassThrough }));
vi.mock("@/components/access/CapabilityGate", () => ({ default: PassThrough }));
vi.mock("@/components/sidebar/WorkspaceSidebar", () => ({ default: () => null }));
vi.mock("@/features/ui-layout/slots", () => ({ LayoutPageBar: () => null }));
vi.mock("@/components/layout/AppShell", () => ({
  default: () => {
    throw pending;
  },
}));

it("preserves desktop frame markers in the outer shared-shell fallback", () => {
  const { container, queryByText } = render(
    <ShellLayout>Loaded workspace</ShellLayout>,
  );

  const shell = container.firstElementChild;
  expect(shell).toHaveAttribute("data-desktop-shell");
  expect(shell?.children).toHaveLength(2);
  expect(shell?.children[0]).toHaveAttribute("data-desktop-sidebar");
  expect(shell?.querySelector(":scope > main")).toHaveAttribute("data-desktop-main");
  expect(queryByText("Loaded workspace")).not.toBeInTheDocument();
});
