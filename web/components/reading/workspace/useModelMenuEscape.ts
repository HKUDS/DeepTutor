import { type RefObject, useEffect } from "react";

/**
 * Close the composer's model menu on Escape and give focus back to its button.
 *
 * The shared model selector only closes on a click outside. In the companion
 * the same Escape would also reach learning mode, so an open menu takes the
 * key first (capture phase) and nothing else sees it.
 */
export function useModelMenuEscape(
  composerRef: RefObject<HTMLElement | null>,
): void {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing) return;
      const trigger = composerRef.current
        ?.querySelector('[data-testid="model-selector-menu"]')
        ?.parentElement?.querySelector<HTMLButtonElement>(
          'button[aria-expanded="true"]',
        );
      if (!trigger) return;
      event.preventDefault();
      event.stopPropagation();
      trigger.click();
      trigger.focus({ preventScroll: true });
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [composerRef]);
}
