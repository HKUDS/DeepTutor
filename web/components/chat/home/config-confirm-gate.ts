import { createContext, useContext, useLayoutEffect } from "react";

/** Set by `CapabilityConfigCard`; a form inside it reports whether it is invalid. */
export const ConfigConfirmGate = createContext<
  ((blocked: boolean) => void) | null
>(null);

/** Keep the surrounding card's Confirm button off while `blocked`. */
export function useBlockConfigConfirm(blocked: boolean) {
  const setBlocked = useContext(ConfigConfirmGate);
  useLayoutEffect(() => {
    if (!setBlocked) return;
    setBlocked(blocked);
    return () => setBlocked(false);
  }, [blocked, setBlocked]);
}
