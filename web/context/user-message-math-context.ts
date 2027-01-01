"use client";

import { createContext, useContext } from "react";

/**
 * Distribution channel for the "Math in my messages" preference that
 * AppShellContext owns.
 *
 * Deliberately tiny: chat messages import this instead of AppShellContext so
 * the shell context is not duplicated into every workspace route that mounts
 * the chat transcript (the route budget caught that regression).
 */
export const UserMessageMathContext = createContext(false);

export function useUserMessageMath(): boolean {
  return useContext(UserMessageMathContext);
}
