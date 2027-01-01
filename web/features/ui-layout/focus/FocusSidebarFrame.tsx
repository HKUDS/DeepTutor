'use client'

import { useAppShell } from '@/context/AppShellContext'

/** Holds the sidebar's place while its code arrives, so the page does not shift. */
export function FocusSidebarFrame() {
  const { sidebarCollapsed } = useAppShell()
  return (
    <div
      aria-hidden
      className={`dt-product-sidebar dt-focus-sidebar h-dvh shrink-0 bg-[var(--secondary)] ${
        sidebarCollapsed ? 'w-[60px]' : 'w-[252px]'
      }`}
    />
  )
}
