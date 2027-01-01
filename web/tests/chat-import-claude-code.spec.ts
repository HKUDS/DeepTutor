import { File as NodeFile } from "node:buffer";

import { describe, expect, it } from "vitest";

import { parseClaudeSession } from "@/lib/chat-import/claude-code";
import type { SessionRef } from "@/lib/chat-import/types";

function sessionRef(records: unknown[]): SessionRef {
  const jsonl = records.map((record) => JSON.stringify(record)).join("\n");
  const file = new NodeFile([jsonl], "session-1.jsonl", {
    lastModified: Date.parse("2026-06-25T12:00:00Z"),
  });

  return {
    externalId: "session-1",
    provisionalTitle: "",
    cwd: "/workspace/project",
    date: "2026-06-25",
    lastModified: file.lastModified,
    sizeBytes: file.size,
    handle: {
      getFile: async () => file as unknown as File,
    } as FileSystemFileHandle,
  };
}

function user(content: unknown, extra: Record<string, unknown> = {}) {
  return { type: "user", message: { role: "user", content }, ...extra };
}

async function contents(records: unknown[]): Promise<string[]> {
  const session = await parseClaudeSession(sessionRef(records));
  return session?.messages.map((message) => message.content) ?? [];
}

describe("parseClaudeSession", () => {
  it("leaves out turns Claude Code wrote under the user role", async () => {
    const session = await parseClaudeSession(
      sessionRef([
        user(
          "<command-name>/clear</command-name>\n  <command-message>clear</command-message>\n  <command-args></command-args>",
        ),
        user("<local-command-stdout></local-command-stdout>"),
        user("Explain Fourier transforms"),
        {
          type: "assistant",
          message: {
            role: "assistant",
            content: [{ type: "text", text: "A Fourier transform..." }],
          },
        },
        user([{ type: "text", text: "[Request interrupted by user]" }]),
        user("This session is being continued from a previous conversation.", {
          isCompactSummary: true,
        }),
        user(
          "<task-notification>\n<status>completed</status>\n</task-notification>",
        ),
      ]),
    );

    expect(session?.title).toBe("Explain Fourier transforms");
    expect(session?.messages.map((message) => message.content)).toEqual([
      "Explain Fourier transforms",
      "A Fourier transform...",
    ]);
  });

  it("keeps a slash command's arguments as the person typed them", async () => {
    await expect(
      contents([
        user(
          "<command-message>review</command-message>\n<command-name>/review</command-name>\n<command-args>check my <b>proof</b></command-args>",
        ),
      ]),
    ).resolves.toEqual(["/review check my <b>proof</b>"]);
  });

  it("keeps a shell command without its output", async () => {
    await expect(
      contents([
        user(
          "<bash-input>ls notes</bash-input>\n<bash-stdout>fourier.md</bash-stdout><bash-stderr></bash-stderr>",
        ),
      ]),
    ).resolves.toEqual(["!ls notes"]);
  });

  it("reads only conversation records", async () => {
    await expect(
      contents([
        user("Explain Fourier transforms"),
        {
          type: "api-request-blob",
          message: { role: "user", content: "Explain Fourier transforms" },
        },
      ]),
    ).resolves.toEqual(["Explain Fourier transforms"]);
  });

  it("keeps a message that only quotes those tags", async () => {
    const quoted = [
      "What does <command-name>/clear</command-name> mean?",
      "<local-command-stdout>a</local-command-stdout> why? <local-command-stdout>b</local-command-stdout>",
      "<div>hello</div>",
    ];

    await expect(contents(quoted.map((text) => user(text)))).resolves.toEqual(
      quoted,
    );
  });
});
