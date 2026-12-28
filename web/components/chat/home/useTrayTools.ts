"use client";

import { useCallback, useSyncExternalStore } from "react";
import { browserStorage } from "@/shared/storage";

const STORAGE_KEY = "deeptutor.composer.tools-expanded";
const CHANGE_EVENT = "deeptutor:composer-tools";

function subscribe(onChange: () => void) {
  window.addEventListener(CHANGE_EVENT, onChange);
  return () => window.removeEventListener(CHANGE_EVENT, onChange);
}

const read = () => browserStorage.readRaw("local", STORAGE_KEY) === "1";

/** Whether the tray lists every tool, remembered in this browser. */
export function useTrayTools() {
  const expanded = useSyncExternalStore(subscribe, read, () => false);
  const toggle = useCallback(() => {
    browserStorage.writeRaw("local", STORAGE_KEY, read() ? "0" : "1");
    window.dispatchEvent(new Event(CHANGE_EVENT));
  }, []);
  return { expanded, toggle };
}
