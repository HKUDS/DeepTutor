import { afterEach, describe, expect, it, vi } from "vitest";

import {
  formatFileSize,
  getWorkspaceFileGrant,
  listWorkspaceFiles,
  trashWorkspaceEntry,
  uploadWorkspaceFile,
  WorkspaceUploadConflictError,
  type WorkspaceFileListing,
} from "@/lib/workspace-files-api";

/**
 * The workspace file manager is admin-only and grant-gated, so the client must
 * get three things right: the workspace id always travels, mutations hit the
 * documented verb, and a backend detail message reaches the UI instead of a
 * generic status code.
 */

interface Captured {
  url: string;
  method: string;
  body: unknown;
}

function stubFetch(response: Response, captured: Captured[] = []) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      captured.push({
        url: String(input),
        method: (init?.method ?? "GET").toUpperCase(),
        body: init?.body ?? null,
      });
      return response;
    }),
  );
  return captured;
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("workspace files API client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends the workspace id and path when listing", async () => {
    const payload: WorkspaceFileListing = {
      path: "题库",
      entries: [
        {
          path: "题库/真题.md",
          name: "真题.md",
          kind: "file",
          size_bytes: 12,
          modified_at: 0,
        },
      ],
      truncated: false,
    };
    const captured = stubFetch(jsonResponse(payload));

    const listing = await listWorkspaceFiles("ws_abc", "题库");

    expect(listing.entries[0].name).toBe("真题.md");
    expect(captured[0].url).toContain("workspace_id=ws_abc");
    expect(captured[0].url).toContain("path=");
  });

  it("reads the grant through the grant endpoint", async () => {
    const captured = stubFetch(
      jsonResponse({
        workspace_id: "ws_abc",
        granted: true,
        granted_at: "2026-01-01T00:00:00Z",
      }),
    );

    const grant = await getWorkspaceFileGrant("ws_abc");

    expect(grant.granted).toBe(true);
    expect(captured[0].url).toContain("/files/grant");
    expect(captured[0].method).toBe("GET");
  });

  it("deletes with a DELETE verb and a JSON body", async () => {
    const captured = stubFetch(
      jsonResponse({
        path: "题库/真题.md",
        trashed: true,
        trash_path: ".deeptutor/trash/batch/真题.md",
        batch: "batch",
      }),
    );

    const result = await trashWorkspaceEntry("ws_abc", "题库/真题.md");

    expect(result.trashed).toBe(true);
    expect(captured[0].method).toBe("DELETE");
    expect(JSON.parse(String(captured[0].body))).toEqual({ path: "题库/真题.md" });
  });

  it("surfaces the backend detail when the grant is missing", async () => {
    stubFetch(
      jsonResponse(
        { detail: "File management is not enabled for this workspace yet." },
        403,
      ),
    );

    await expect(listWorkspaceFiles("ws_abc")).rejects.toThrow(
      /File management is not enabled/,
    );
  });

  it("sends overwrite only when requested and surfaces upload conflicts", async () => {
    const file = new File(["new content"], "notes.md");
    const conflict = stubFetch(jsonResponse({ detail: "File already exists." }, 409));
    await expect(uploadWorkspaceFile("ws_abc", ".", file)).rejects.toThrow(
      WorkspaceUploadConflictError,
    );
    expect(conflict[0].url).toContain("overwrite=false");

    const replacement = stubFetch(jsonResponse({ name: file.name }));
    await expect(uploadWorkspaceFile("ws_abc", ".", file, true)).resolves.toMatchObject({
      name: file.name,
    });
    expect(replacement[0].url).toContain("overwrite=true");
  });

  it("formats sizes for the listing", () => {
    expect(formatFileSize(null)).toBe("—");
    expect(formatFileSize(512)).toBe("512 B");
    expect(formatFileSize(2048)).toBe("2.0 KB");
    expect(formatFileSize(5 * 1024 * 1024)).toBe("5.0 MB");
  });
});
