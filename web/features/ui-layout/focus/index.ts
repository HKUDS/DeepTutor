import dynamic from "next/dynamic";
import type { SidebarShellProps, UiLayoutSlots } from "../types";
import { FocusPageBar } from "./FocusPageBar";
import { FocusSidebarFrame } from "./FocusSidebarFrame";
import { FocusGreeting } from "./FocusGreeting";
import { FocusTabBar } from "./FocusTabBar";

/**
 * Five fixed places in the sidebar, recent conversations under them, and one
 * row of tabs at the top of the content for the pages inside a place.
 */
export const focusSlots: UiLayoutSlots = {
  // Its own chunk, so the other layouts do not download a sidebar they never show.
  SidebarShell: dynamic<SidebarShellProps>(
    () => import("./FocusSidebarShell").then((module) => module.FocusSidebarShell),
    { loading: FocusSidebarFrame },
  ),
  PageBar: FocusPageBar,
  TabBar: FocusTabBar,
  LearningHome: dynamic(() => import("./FocusLearningHome").then((module) => module.FocusLearningHome)),
  ResourcesHome: dynamic(() => import("./FocusResourcesHome").then((module) => module.FocusResourcesHome)),
  ChatGreeting: FocusGreeting,
  ChatResume: dynamic(() => import("./FocusChatResume").then((module) => module.FocusChatResume), { ssr: false }),
};
