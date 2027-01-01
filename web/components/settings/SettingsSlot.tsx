"use client";

import dynamic from "next/dynamic";
import { useSelectedLayoutSegments } from "next/navigation";
import { showsSettings } from "@/lib/page-cover";

const SettingsWindow = dynamic(() => import("./SettingsWindow"));

/** The one settings window; it stays mounted, unsaved edits included, across sections. */
export default function SettingsSlot({
  children,
}: {
  children: React.ReactNode;
}) {
  return showsSettings(useSelectedLayoutSegments()) ? (
    <SettingsWindow>{children}</SettingsWindow>
  ) : (
    children
  );
}
