import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

test("macOS window lifecycle uses native display events", { skip: process.platform !== "darwin" }, async t => {
  const home = await mkdtemp(path.join(os.tmpdir(), "deeptutor-mac-window-"));
  t.after(() => rm(home, { recursive: true, force: true }));
  const env = { ...process.env, OPEN_DEEPTUTOR_TEST_HOME: home };
  delete env.ELECTRON_RUN_AS_NODE;
  const child = spawn(createRequire(import.meta.url)("electron"), [
    fileURLToPath(new URL("./fixtures/macos-window.mjs", import.meta.url)),
  ], { env, stdio: ["ignore", "pipe", "pipe"] });
  let output = "";
  child.stdout.on("data", chunk => { output += chunk; });
  child.stderr.on("data", chunk => { output += chunk; });
  const timer = setTimeout(() => child.kill(), 30000);
  try {
    const code = await new Promise((resolve, reject) => { child.once("error", reject); child.once("close", resolve); });
    assert.equal(code, 0, output);
  } finally {
    clearTimeout(timer);
  }
});
