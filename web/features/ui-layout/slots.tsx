"use client";

import { useUiLayout } from "@/hooks/useUiLayout";
import type { UiLayout } from "@/lib/ui-layout";
import { classicSlots } from "./classic";
import { focusSlots } from "./focus";
import { modernSlots } from "./modern";
import type { SidebarShellProps, UiLayoutSlots } from "./types";

const UI_LAYOUT_SLOTS: Record<UiLayout, UiLayoutSlots> = {
  classic: classicSlots,
  modern: modernSlots,
  focus: focusSlots,
};

function useSlots(): UiLayoutSlots {
  return UI_LAYOUT_SLOTS[useUiLayout()];
}

// Shared code renders these and never the variants' components directly.

export function LayoutSidebarShell(props: SidebarShellProps) {
  const { SidebarShell } = useSlots();
  return <SidebarShell {...props} />;
}

export function LayoutPageBar() {
  const { PageBar } = useSlots();
  return PageBar ? <PageBar /> : null;
}

export function LayoutLearningHome() {
  const { LearningHome } = useSlots();
  return <LearningHome />;
}

export function LayoutResourcesHome() {
  const { ResourcesHome } = useSlots();
  return <ResourcesHome />;
}

export function LayoutTabBar() {
  const { TabBar } = useSlots();
  return TabBar ? <TabBar /> : null;
}

export function LayoutChatResume() {
  const { ChatResume } = useSlots();
  return ChatResume ? <ChatResume /> : null;
}

export function LayoutChatGreeting({ fallback }: { fallback: string }) {
  const { ChatGreeting } = useSlots();
  return ChatGreeting ? <ChatGreeting fallback={fallback} /> : fallback;
}
