import assert from "node:assert/strict";
import { app, nativeTheme } from "electron";
import { once } from "node:events";
import { registerHooks } from "node:module";
import { setTimeout as delay } from "node:timers/promises";

app.setPath("userData", process.env.OPEN_DEEPTUTOR_TEST_HOME);
const main = new URL("../../src/main.mjs", import.meta.url).href;
registerHooks({ resolve(specifier, context, next) {
  if (context.parentURL === main && specifier === "./bundles.mjs") {
    return { url: new URL("./window-runtime.mjs", import.meta.url).href, shortCircuit: true };
  }
  return next(specifier, context);
}});

async function verify() {
  await app.whenReady();
  const created = new Promise(resolve => app.once("browser-window-created", (_event, window) => {
    assert.equal(window.isVisible(), false);
    app.emit("second-instance");
    assert.equal(window.isVisible(), false);
    resolve(window);
  }));
  await import(main);
  const window = await created;
  if (!window.isVisible()) await once(window, "show");
  assert.equal(window.isVisible(), true);
  const layout = window.listeners("resize").find(callback => window.listeners("enter-full-screen").includes(callback));
  assert.ok(layout && window.listeners("leave-full-screen").includes(layout));
  const entered = once(window, "enter-full-screen");
  window.setFullScreen(true);
  await entered;
  const left = once(window, "leave-full-screen");
  window.setFullScreen(false);
  await left;
}

verify().then(() => app.exit(0), err => { console.error(err); app.exit(1); });
