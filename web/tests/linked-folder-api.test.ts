import assert from "node:assert/strict";
import test from "node:test";

import {
  linkFolder,
  listLinkedFolders,
  syncLinkedFolder,
  unlinkFolder,
} from "../features/knowledge/api/folders";
import {
  folderChangeConfirmed,
  OutcomeUnknownError,
} from "../features/knowledge/model/outcome";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stubFetch(
  handler: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>,
): () => void {
  const original = globalThis.fetch;
  globalThis.fetch = handler;
  return () => {
    globalThis.fetch = original;
  };
}

test("linked-folder API methods preserve encoded resource identifiers", async () => {
  const requests: Array<{ url: string; init?: RequestInit }> = [];
  const folder = {
    id: "folder/1",
    path: "/notes",
    added_at: "2026-09-09T10:00:00",
    file_count: 2,
    last_sync: null,
  };
  const restore = stubFetch(async (input, init) => {
    requests.push({ url: String(input), init });
    if (requests.length === 1) return jsonResponse(200, [folder]);
    if (requests.length === 2) return jsonResponse(200, folder);
    if (requests.length === 3) return new Response(null, { status: 204 });
    return jsonResponse(200, {
      message: "Syncing 2 files from linked folder",
      folder_path: "/notes",
      files: [],
      new_files: 1,
      modified_files: 1,
      file_count: 2,
      task_id: "sync-task",
    });
  });

  try {
    assert.deepEqual(
      await listLinkedFolders("Team Notes/2026"),
      [folder],
    );
    assert.deepEqual(await linkFolder("Team Notes/2026", "/notes"), folder);
    await unlinkFolder("Team Notes/2026", "folder/1");
    const result = await syncLinkedFolder("Team Notes/2026", "folder/1");
    assert.equal(result.task_id, "sync-task");
  } finally {
    restore();
  }

  assert.equal(
    requests[0].url.split("?")[0],
    "/api/knowledge-bases/Team%20Notes%2F2026/linked-folders",
  );
  assert.equal(
    requests[1].url.split("?")[0],
    "/api/knowledge-bases/Team%20Notes%2F2026/link-folder",
  );
  assert.equal(requests[1].init?.method, "POST");
  assert.deepEqual(JSON.parse(String(requests[1].init?.body)), {
    folder_path: "/notes",
  });
  assert.equal(
    requests[2].url.split("?")[0],
    "/api/knowledge-bases/Team%20Notes%2F2026/linked-folders/folder%2F1",
  );
  assert.equal(requests[2].init?.method, "DELETE");
  assert.equal(
    requests[3].url.split("?")[0],
    "/api/knowledge-bases/Team%20Notes%2F2026/sync-folder/folder%2F1",
  );
  assert.equal(requests[3].init?.method, "POST");
});

test("linked-folder API surfaces backend error details", async () => {
  const restore = stubFetch(async () =>
    jsonResponse(400, { detail: "Path is not a directory" }),
  );
  try {
    await assert.rejects(
      () => linkFolder("kb", "/not-a-folder"),
      /Path is not a directory/,
    );
  } finally {
    restore();
  }
});

test("a reported server failure stays a failure", async () => {
  const restore = stubFetch(async () =>
    jsonResponse(500, { detail: "Disk is full" }),
  );
  try {
    await assert.rejects(
      () => unlinkFolder("kb", "folder-1"),
      (error: unknown) =>
        error instanceof Error &&
        !(error instanceof OutcomeUnknownError) &&
        error.message === "Disk is full",
    );
  } finally {
    restore();
  }
});

test("a lost answer is unknown, and the change is sent only once", async () => {
  const answers: Record<string, () => Promise<Response>> = {
    "lost connection": async () => {
      throw new TypeError("Failed to fetch");
    },
    "proxy error page": async () =>
      new Response("Internal Server Error", { status: 500 }),
    "cut-off success": async () => new Response('{"id":', { status: 200 }),
  };
  for (const [name, answer] of Object.entries(answers)) {
    let calls = 0;
    const restore = stubFetch(() => {
      calls += 1;
      return answer();
    });
    try {
      await assert.rejects(
        () => linkFolder("kb", "/notes"),
        OutcomeUnknownError,
        name,
      );
      assert.equal(calls, 1, name);
    } finally {
      restore();
    }
  }
});

test("only a fresh list that shows the change confirms it", () => {
  const folder = { id: "a", path: "/Users/me/notes", last_sync: "t1" };
  const link = { action: "link", knownIds: [] as string[] } as const;

  assert.ok(
    folderChangeConfirmed({ ...link, path: "/Users/me/notes/" }, [folder]),
  );
  assert.ok(folderChangeConfirmed({ ...link, path: "~/notes" }, [folder]));
  assert.ok(
    !folderChangeConfirmed({ ...link, path: "~/notes", knownIds: ["a"] }, [
      folder,
    ]),
  );
  assert.ok(!folderChangeConfirmed({ ...link, path: "~/" }, [folder]));
  assert.ok(!folderChangeConfirmed({ ...link, path: "/notes" }, [folder]));

  const target = { path: folder.path, folderId: "a" };
  assert.ok(!folderChangeConfirmed({ action: "unlink", ...target }, [folder]));
  assert.ok(folderChangeConfirmed({ action: "unlink", ...target }, []));

  const sync = { action: "sync", ...target } as const;
  assert.ok(!folderChangeConfirmed({ ...sync, lastSync: "t1" }, [folder]));
  assert.ok(folderChangeConfirmed({ ...sync, lastSync: null }, [folder]));
  assert.ok(!folderChangeConfirmed({ ...sync, lastSync: null }, []));
});
