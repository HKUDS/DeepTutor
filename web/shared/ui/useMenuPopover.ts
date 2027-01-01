"use client";

import { useEffect, useRef, type Dispatch, type SetStateAction } from "react";

/**
 * Menu-button behaviour for a small popover: focus the checked, current or
 * first item on open, close on outside pointer or Escape, and move between menu
 * items with the arrow keys. Focus returns to the trigger on Escape, and when
 * an item chosen by keyboard closes the menu without moving focus itself.
 */
export function useMenuPopover<T extends HTMLElement>(
  open: boolean,
  setOpen: Dispatch<SetStateAction<boolean>>,
  trigger?: HTMLElement,
) {
  const rootRef = useRef<T>(null);
  const byKeyboard = useRef(false);
  useEffect(() => {
    if (!open) return;
    const root = rootRef.current;
    const first =
      root?.querySelector<HTMLElement>('[role="menuitemradio"][aria-checked="true"]') ??
      root?.querySelector<HTMLElement>('[role="menuitem"][aria-current="page"]') ??
      root?.querySelector<HTMLElement>('[role^="menuitem"]');
    first?.focus();
    const dismiss = (event: PointerEvent) => {
      byKeyboard.current = false;
      if (!root?.contains(event.target as Node) && !trigger?.contains(event.target as Node)) setOpen(false);
    };
    const keys = (event: KeyboardEvent) => {
      // These keys belong to the input method while it is composing.
      if (event.isComposing || event.keyCode === 229) return;
      byKeyboard.current = true;
      if (event.key === "Escape") {
        // Only the menu closes, not the drawer it may be open in.
        event.preventDefault();
        setOpen(false);
        (trigger ?? root?.querySelector<HTMLElement>('[aria-haspopup="menu"]'))?.focus();
        return;
      }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      event.preventDefault();
      const items = [...(root?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? [])];
      const index = items.indexOf(document.activeElement as HTMLElement);
      const next = event.key === "ArrowDown" ? index + 1 : index - 1;
      items[(next + items.length) % items.length]?.focus();
    };
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", keys);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", keys);
    };
  }, [open, setOpen, trigger]);
  useEffect(() => {
    if (!open) return;
    const root = rootRef.current;
    byKeyboard.current = false;
    return () => {
      // The chosen item unmounted with the menu. After a pointer, focus stays
      // put: returning it would raise the trigger's tooltip.
      if (!byKeyboard.current || document.activeElement !== document.body) return;
      const button = trigger ?? root?.querySelector<HTMLElement>('[aria-haspopup="menu"]');
      if (button?.isConnected) button.focus();
    };
  }, [open, trigger]);
  return rootRef;
}
