import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SidebarNav } from "@/components/sidebar/SidebarNav";
import { CATEGORIES, CategoryTabs } from "@/components/sidebar/CategoryNavigation";

const unreadMock = vi.hoisted(() => ({
  badgeLabel: null as string | null,
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/chat",
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock("@/hooks/useCompanionUnread", () => ({
  useCompanionUnread: () => ({
    companionId: "comp-1",
    unreadCount: unreadMock.badgeLabel === "99+" ? 120 : Number(unreadMock.badgeLabel || 0),
    badgeLabel: unreadMock.badgeLabel,
    lastProactiveAt: null,
    hasDeliveryFailure: false,
    markRead: vi.fn(),
    refresh: vi.fn(),
  }),
}));

vi.mock("@/components/access/CapabilityAccessContext", () => ({
  useCapabilityAccess: () => ({ has: () => true }),
}));

vi.mock("@/hooks/useModules", () => ({
  useModules: () => ({ modules: [{ id: "partners", enabled: true, ready: true }] }),
  moduleRouteAvailable: () => true,
}));

vi.mock("@/hooks/useAuthStatus", () => ({
  useAuthStatus: () => ({ learningPolicy: null }),
}));

beforeEach(() => {
  localStorage.clear();
  unreadMock.badgeLabel = null;
});

afterEach(() => {
  cleanup();
});

it("hides badge when unread is 0, shows count in expanded sidebar, 99+ over 99, and dot in collapsed rail", () => {
  const noop = vi.fn();

  // 0 unread -> no badge
  const { rerender } = render(
    <SidebarNav collapsed={false} onHomeClick={noop} onNavigate={noop} />,
  );
  expect(screen.queryByTestId("companion-unread-badge")).not.toBeInTheDocument();

  // 3 unread in expanded sidebar -> numeric badge "3"
  unreadMock.badgeLabel = "3";
  rerender(<SidebarNav collapsed={false} onHomeClick={noop} onNavigate={noop} />);
  expect(screen.getByTestId("companion-unread-badge")).toHaveTextContent("3");

  // >99 unread -> "99+"
  unreadMock.badgeLabel = "99+";
  rerender(<SidebarNav collapsed={false} onHomeClick={noop} onNavigate={noop} />);
  expect(screen.getByTestId("companion-unread-badge")).toHaveTextContent("99+");

  // Collapsed rail -> unread dot with accessible aria-label
  rerender(<SidebarNav collapsed={true} onHomeClick={noop} onNavigate={noop} />);
  expect(screen.getByTestId("companion-unread-dot")).toHaveAttribute(
    "aria-label",
    "companion.unread.badgeAria",
  );
});

it("keeps category tab svg icons as direct children and renders unread badge on partners tab", () => {
  unreadMock.badgeLabel = "2";
  const nav = {
    category: "home" as const,
    categories: [...CATEGORIES],
    visited: [],
    select: vi.fn(),
    allowedSurfaces: null,
  };
  render(<CategoryTabs nav={nav} collapsed={false} />);

  const partnersTab = document.getElementById("category-partners");
  expect(partnersTab).not.toBeNull();
  // modern.css hides inactive `[role="tab"] > span:not(.dt-category-pill)`,
  // so icons must remain direct `<svg>` children and badges must not be `<span>`.
  expect(partnersTab?.querySelector(":scope > svg")).not.toBeNull();
  const badge = screen.getByTestId("companion-unread-badge");
  expect(badge).toHaveTextContent("2");
  expect(badge.tagName).not.toBe("SPAN");
});
