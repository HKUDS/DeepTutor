export const PRACTICE_SOLVE_PARAM = "practiceSolve";

const STORAGE_PREFIX = "deeptutor:practice-solve:";
const HANDOFF_TTL_MS = 5 * 60 * 1000;

interface PracticeSolveRequest {
  prompt: string;
  workspaceId: string | null;
}

export function stagePracticeSolve(request: PracticeSolveRequest): string | null {
  try {
    const storage = window.localStorage;
    const now = Date.now();
    for (let index = storage.length - 1; index >= 0; index--) {
      const key = storage.key(index);
      if (key?.startsWith(STORAGE_PREFIX)) {
        const createdAt = Number(key.slice(STORAGE_PREFIX.length).split("-", 1)[0]);
        if (now - createdAt >= HANDOFF_TTL_MS) storage.removeItem(key);
      }
    }

    const random = window.crypto.getRandomValues(new Uint32Array(4)).join("-");
    const id = `${now}-${random}`;
    storage.setItem(STORAGE_PREFIX + id, JSON.stringify({
      ...request,
      workspaceId: request.workspaceId || null,
    }));
    return id;
  } catch {
    return null;
  }
}

export function consumePracticeSolve(id: string, workspaceId: string | null): string | null {
  const createdAt = Number(id.split("-", 1)[0]);
  const age = Date.now() - createdAt;
  if (!Number.isFinite(age) || age < 0 || age >= HANDOFF_TTL_MS) return null;

  try {
    const storage = window.localStorage;
    const key = STORAGE_PREFIX + id;
    const raw = storage.getItem(key);
    if (!raw) return null;

    const request: Partial<PracticeSolveRequest> | null = JSON.parse(raw);
    // General is an empty string in the URL and null in chat session state.
    const stagedWorkspaceId = request?.workspaceId === "" ? null : request?.workspaceId;
    if (!request || stagedWorkspaceId !== (workspaceId || null) || typeof request.prompt !== "string") {
      return null;
    }

    storage.removeItem(key);
    return request.prompt.trim() || null;
  } catch {
    return null;
  }
}
