import type { ChatWorkspaceRegistration } from "@/lib/workspace-types";

/**
 * The account's workspace list, held once for every menu, sidebar and composer.
 *
 * `rows` may be a retained list while `refreshing`, so a missing id only means
 * "no such workspace" once the state has settled without an error.
 */
export interface ChatWorkspaceList {
  owner: string | null;
  rows: ChatWorkspaceRegistration[];
  /** The server has answered at least once for this owner. */
  loaded: boolean;
  refreshing: boolean;
  error: string;
}

export const EMPTY_WORKSPACE_LIST: ChatWorkspaceList = {
  owner: null, rows: [], loaded: false, refreshing: false, error: "",
};

let list = EMPTY_WORKSPACE_LIST;
let latestRequest = 0;
/** Responses to requests up to this one are older than what `list` holds. */
let settledRequest = 0;
const listeners = new Set<() => void>();

function publish(next: ChatWorkspaceList) {
  list = next;
  for (const listener of [...listeners]) listener();
}

export function chatWorkspaceList(): ChatWorkspaceList {
  return list;
}

export function subscribeChatWorkspaces(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function readCachedChatWorkspaces(owner: string | null): ChatWorkspaceRegistration[] {
  return owner && list.owner === owner ? list.rows : [];
}

/** Hold a list the server confirmed; a request sent after it is still awaited. */
export function writeCachedChatWorkspaces(
  owner: string, rows: ChatWorkspaceRegistration[], request = latestRequest,
) {
  settledRequest = request;
  publish({ owner, rows, loaded: true, refreshing: request < latestRequest, error: "" });
}

/**
 * Show a created, renamed or archived workspace without waiting for the next
 * list. Requests sent before the change can no longer answer for it.
 */
export function applySavedChatWorkspace(owner: string | null, row: ChatWorkspaceRegistration) {
  if (!owner || row.kind !== "workspace") return;
  settledRequest = latestRequest;
  const base = list.owner === owner ? list : { ...EMPTY_WORKSPACE_LIST, owner };
  const known = base.rows.some(item => item.workspace_id === row.workspace_id);
  publish({
    ...base,
    refreshing: false,
    rows: known
      ? base.rows.map(item => (item.workspace_id === row.workspace_id ? row : item))
      : [...base.rows, row],
  });
}

/** Ask the server for the list. The newest answer wins, whatever the order of arrival. */
export async function refreshChatWorkspaces(
  owner: string,
  load: () => Promise<ChatWorkspaceRegistration[]>,
  isCurrentOwner: () => boolean,
): Promise<void> {
  const request = ++latestRequest;
  publish(list.owner === owner
    ? { ...list, refreshing: true }
    : { ...EMPTY_WORKSPACE_LIST, owner, refreshing: true });
  const superseded = () => request <= settledRequest || list.owner !== owner || !isCurrentOwner();
  try {
    const rows = await load();
    if (superseded()) return;
    writeCachedChatWorkspaces(owner, rows.filter(row => row.kind === "workspace"), request);
  } catch (err) {
    // An older failure says nothing about the request still in flight.
    if (superseded() || request < latestRequest) return;
    publish({ ...list, refreshing: false, error: err instanceof Error ? err.message : String(err) });
  }
}

/** Forget everything at an account boundary, including answers still in flight. */
export function resetChatWorkspacesCache() {
  settledRequest = latestRequest;
  publish(EMPTY_WORKSPACE_LIST);
}
