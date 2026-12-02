import type { ChatWorkspaceRegistration } from "@/lib/workspaces-api";

// The sidebar mounts a fresh workspace menu when it collapses or expands.
// Starting that menu with an empty list makes the workspace glyph fall back to
// "Workspace unavailable" for one render, which flashes a different letter and
// tint. Keep the last successful rows at module scope so a remount paints the
// known workspace immediately and refreshes behind it.
//
// Workspace names are account-scoped: auth transitions call the reset below so
// a login, logout or cross-tab boundary never paints the previous account's
// rows on the next mount.
let cachedWorkspaces: ChatWorkspaceRegistration[] | null = null;
let cachedError = "";

export function readCachedChatWorkspaces(): ChatWorkspaceRegistration[] {
  return cachedWorkspaces ?? [];
}

export function readCachedChatWorkspacesError(): string {
  return cachedError;
}

export function writeCachedChatWorkspaces(rows: ChatWorkspaceRegistration[]): void {
  cachedWorkspaces = rows;
  cachedError = "";
}

export function writeCachedChatWorkspacesError(message: string): void {
  cachedError = message;
}

export function resetChatWorkspacesCache(): void {
  cachedWorkspaces = null;
  cachedError = "";
}
