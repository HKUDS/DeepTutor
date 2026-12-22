"use client";

import { useEffect, useRef, type Dispatch, type SetStateAction } from "react";

/**
 * Menu-button behaviour for a small popover: focus the checked or first item
 * on open, close on outside pointer or Escape, and navigate with arrow keys.
 */
export function useMenuPopover<T extends HTMLElement>(
  open: boolean,
  setOpen: Dispatch<SetStateAction<boolean>>,
  triggerOrRole?: HTMLElement | "menuitem" | "menuitemradio",
) {
  const rootRef = useRef<T>(null);
  const trigger = typeof triggerOrRole === "string" ? undefined : triggerOrRole;
  const itemRole = typeof triggerOrRole === "string" ? triggerOrRole : "menuitem";
  useEffect(() => {
    if (!open) return;
    const root = rootRef.current;
    const getTrigger = () => trigger ?? root?.querySelector<HTMLElement>('[aria-haspopup="menu"]');
    const insideDialog = !!(root?.closest("dialog") ?? getTrigger()?.closest("dialog"));
    const selector = `[role="${itemRole}"]`;
    const initialItem = root?.querySelector<HTMLElement>(`${selector}[aria-checked="true"]`)
      ?? root?.querySelector<HTMLElement>(`${selector}[aria-current="page"]`)
      ?? root?.querySelector<HTMLElement>(selector);
    initialItem?.focus({ preventScroll: insideDialog });
    const dismiss = (event: PointerEvent) => {
      if (!root?.contains(event.target as Node) && !trigger?.contains(event.target as Node)) setOpen(false);
    };
    const keys = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        getTrigger()?.focus({ preventScroll: insideDialog });
        return;
      }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      event.preventDefault();
      const items = [...(root?.querySelectorAll<HTMLElement>(selector) ?? [])];
      const index = items.indexOf(document.activeElement as HTMLElement);
      const next = event.key === "ArrowDown" ? index + 1 : index - 1;
      const item = items[(next + items.length) % items.length];
      item?.focus({ preventScroll: insideDialog });
      const menu = item?.closest('[role="menu"]');
      if (insideDialog && item && menu) {
        const row = item.getBoundingClientRect();
        const viewport = menu.getBoundingClientRect();
        if (row.top < viewport.top) menu.scrollTop += row.top - viewport.top;
        if (row.bottom > viewport.bottom) menu.scrollTop += row.bottom - viewport.bottom;
      }
    };
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", keys);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", keys);
    };
  }, [open, setOpen, trigger, itemRole]);
  return rootRef;
}
