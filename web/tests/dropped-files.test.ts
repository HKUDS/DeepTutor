import assert from "node:assert/strict";
import test from "node:test";
import { strFromU8, unzipSync } from "fflate";

import { readDroppedFiles } from "../lib/dropped-files";

type Tree = { [name: string]: string | Tree };

function entry(name: string, node: string | Tree): FileSystemEntry {
  if (typeof node === "string") {
    return {
      name,
      isDirectory: false,
      file: (done: (file: File) => void) => done(new File([node], name)),
    } as unknown as FileSystemEntry;
  }
  return {
    name,
    isDirectory: true,
    createReader: () => {
      // Browsers hand a folder out in batches, then an empty one.
      const left = Object.entries(node).map(([child, value]) =>
        entry(child, value),
      );
      return {
        readEntries: (done: (batch: FileSystemEntry[]) => void) =>
          done(left.splice(0, 2)),
      };
    },
  } as unknown as FileSystemEntry;
}

function drop(dropped: Tree): DataTransfer {
  const files = Object.keys(dropped).map((name) => {
    const node = dropped[name];
    return new File([typeof node === "string" ? node : ""], name);
  });
  return {
    files,
    items: Object.entries(dropped).map(([name, node], index) => ({
      kind: "file",
      getAsFile: () => files[index],
      webkitGetAsEntry: () => entry(name, node),
    })),
  } as unknown as DataTransfer;
}

test("plain files pass through untouched", async () => {
  const data = drop({ "a.txt": "a", "b.zip": "b" });
  const { files, unreadable } = await readDroppedFiles(data);
  assert.deepEqual(files, Array.from(data.files));
  assert.deepEqual(unreadable, []);
});

test("a folder becomes one zip with its paths, minus hidden and generated files", async () => {
  const { files } = await readDroppedFiles(
    drop({
      技能: {
        "SKILL.md": "playbook",
        ".DS_Store": "junk",
        ".git": { config: "junk" },
        node_modules: { "x.js": "junk" },
        references: { "a.md": "a", "b.md": "b", "c.md": "c" },
      },
      "note.txt": "note",
    }),
  );
  assert.deepEqual(
    files.map((file) => file.name),
    ["技能.zip", "note.txt"],
  );
  const unzipped = unzipSync(new Uint8Array(await files[0].arrayBuffer()));
  assert.deepEqual(Object.keys(unzipped).sort(), [
    "技能/SKILL.md",
    "技能/references/a.md",
    "技能/references/b.md",
    "技能/references/c.md",
  ]);
  assert.equal(strFromU8(unzipped["技能/SKILL.md"]), "playbook");
});

test("a folder with nothing usable is reported by name", async () => {
  const { files, unreadable } = await readDroppedFiles(
    drop({ empty: { ".hidden": "x" }, "note.txt": "note" }),
  );
  assert.deepEqual(files.map((file) => file.name), ["note.txt"]);
  assert.deepEqual(unreadable, ["empty"]);
});
