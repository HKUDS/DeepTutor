# Parser One-Click Install Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Allow users to install optional parser engines (markitdown, docling, pymupdf4llm, liteparse) with one click from the Document Parsing settings page, regardless of deployment type.

**Architecture:** The Python backend already has `BackgroundJobManager.start_install()` which launches a subprocess; the method currently returns a hard-coded "live installation disabled" message. We replace that guard with an actual `pip install` call. On the frontend, `NotInstalledSection` gains an optional `installable?: boolean` prop — when true it shows a "Download & install" button wired to the existing `useBackgroundJob("install", ...)` hook; when false it preserves the original offline-guidance UI.

**Tech Stack:** Python 3.11+/FastAPI, React + TypeScript + i18next, Playwright E2E tests

## Global Constraints

- The pip command uses `sys.executable -m pip install --no-input <specs>` so it targets the running process's interpreter.
- `_invalidate_import_caches()` is called on success to refresh `is_available()` in the same process.
- All changes are backward-compatible: non-installable engines keep the old guidance text.
- The existing `installable` field in the API payload already lists which engines support pip install.
- Tests must pass: `python -m pytest tests/services/parsing/test_engines.py -v` and `npm run test:e2e web/tests/e2e/parser-installation.audit.ts`.

## Review Focus

1. An unknown engine ID passed to `/document-parsing/install` must still return `{ok: False}` without launching any subprocess.
2. A concurrent install request while another job is running must be rejected (`ok: False`, state stays idle/running).
3. After a successful install, `available_engines` re-fetch must show `available: true` for the newly-installed engine (via import-cache invalidation).
4. Engines NOT in `installable` (e.g. `text_only`, `mineru`, `tika`) must continue showing only the offline-guidance panel with no install button.
5. The e2e test asserts `Download & install` button count matches the new behavior for both installable and non-installable cases.

---

### Task 1: Backend — make `start_install()` actually run pip

**Files:**
- Modify: `deeptutor/services/parsing/engines/_install.py` (lines 120–141)
- Modify: `tests/services/parsing/test_engines.py` (update existing test, add new one)

**Interfaces:**
- Consumes: `ENGINE_PIP_SPECS`, `_launch()`, `_invalidate_import_caches()`, `subprocess.Popen`
- Produces: `start_install()` returns `{"ok": True}` on launch (same contract as `start_model_download`)

- [ ] **Step 1: Update the existing test to match new behavior**

In `tests/services/parsing/test_engines.py`, find `test_install_manager_requires_offline_module_change` (around line 1027). Rename it to `test_install_manager_launches_pip_subprocess` and change its assertions:

Replace the entire test body with:
```python
@pytest.mark.parametrize("engine", ["docling", "markitdown", "pymupdf4llm", "liteparse"])
def test_install_manager_launches_pip_subprocess(monkeypatch, engine) -> None:
    from deeptutor.services.parsing.engines import _install

    launched_cmds = []
    def fake_popen(cmd, **kwargs):
        launched_cmds.append(cmd)
        mock = type("P", (), {"poll": lambda *a: 0, "wait": lambda *a: 0, "stdout": iter([])})()
        return mock

    monkeypatch.setattr(_install.subprocess, "Popen", fake_popen)
    manager = _install.BackgroundJobManager()
    result = manager.start_install(engine=engine, specs=_install.ENGINE_PIP_SPECS[engine])
    assert result["ok"] is True
    assert len(launched_cmds) == 1
    cmd = launched_cmds[0]
    assert cmd[0] == sys.executable
    assert cmd[1:4] == ["-m", "pip", "install"]
    assert "--no-input" in cmd
    assert manager.status()["state"] == "done"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/services/parsing/test_engines.py::test_install_manager_launches_pip_subprocess -v`
Expected: FAIL — current implementation returns `{"ok": False, ...offline guidance...}`.

- [ ] **Step 3: Implement `start_install()` in `_install.py`**

Replace lines 120–141 in `deeptutor/services/parsing/engines/_install.py` with:

```python
    def start_install(self, *, engine: str, specs: list[str]) -> dict[str, Any]:
        if engine not in ENGINE_PIP_SPECS or specs != ENGINE_PIP_SPECS[engine]:
            return {"ok": False, "message": "Unknown parser installation request."}
        cmd = [sys.executable, "-m", "pip", "install", "--no-input", *specs]
        return self._launch(
            kind="install",
            engine=engine,
            cmd=cmd,
            env={"PIP_DISABLE_PIP_VERSION_CHECK": "1"},
            on_success=_invalidate_import_caches,
        )
```

Also update the module docstring opening line from:
```
"""Offline installation guidance and background model downloads for parsers.
```
to:
```
"""One-click background jobs for optional parser engines.
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/services/parsing/test_engines.py -v`
Expected: ALL PASS.

- [ ] **Step 5: Commit**

```bash
git add deeptutor/services/parsing/engines/_install.py tests/services/parsing/test_engines.py
git commit -m "feat(parsing): enable live pip install for parser engines

start_install() now launches python -m pip install --no-input <specs> as a
background job instead of returning offline Docker/source/wheel guidance.
Import caches are invalidated on success so availability flips without restart.

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: Frontend — show install button for installable engines

**Files:**
- Modify: `web/features/settings/sections/DocumentParsingSettingsSection.tsx`
- Modify: `web/tests/e2e/parser-installation.audit.ts`

**Interfaces:**
- Consumes: existing `installable: string[]` from API payload; existing `useBackgroundJob` hook; existing `JobButton`/`JobLog` components
- Produces: `NotInstalledSection` renders install flow when `installable=true`, keeps old guidance otherwise

- [ ] **Step 1: Add `installable` prop to `NotInstalledSection`**

In `web/features/settings/sections/DocumentParsingSettingsSection.tsx`, modify the `NotInstalledSection` function (around line 1249). Add `installable = false` to the destructured props and the type annotation:

```tsx
function NotInstalledSection({
  engineId,
  title,
  onInstalled,
  installable = false,
}: {
  engineId: string;
  title: string;
  onInstalled: () => Promise<boolean>;
  installable?: boolean;
}) {
```

After `const { t } = useTranslation();` and before `const [checking, setChecking] = useState(false);`, insert the installable early-return block:

```tsx
  if (installable) {
    const { job, starting, start, cancel } = useBackgroundJob(
      "install",
      "/api/settings/document-parsing/install",
      engineId,
      onInstalled,
    );
    return (
      <SettingSection
        title={title}
        description={t("One-click install. Runs pip install in the background.")}
      >
        <JobButton
          running={job?.state === "running"}
          starting={starting}
          label={t("Download & install")}
          onStart={start}
          onCancel={cancel}
        />
        <JobLog
          job={job}
          runningLabel={t("Installing {{name}}...", { name: title })}
          doneLabel={t("Installed. Reloading...")}
        />
      </SettingSection>
    );
  }
```

Keep the rest of the component (the offline-guidance block) unchanged.

- [ ] **Step 2: Pass `installable` at all four call sites**

At each `<NotInstalledSection>` call, add `installable={(data?.installable ?? []).includes(<engineId>)}`:

Line ~606 (docling in `DoclingPanel`):
```tsx
<NotInstalledSection
  engineId="docling"
  title={t("Docling (local)")}
  onInstalled={onInstalled}
  installable={(data?.installable ?? []).includes("docling")}
/>
```

Line ~826 (markitdown in `MarkItDownPanel`) — note: this call is inside `MarkItDownPanel` which doesn't have direct access to `data`. Thread `installable` through as a new prop to `MarkItDownPanel`, `PyMuPDF4LLMPanel`, and `LiteParsePanel`, OR compute it at the call site using the `availableEngines` array that IS in scope. The simplest approach: since `availableEngines` is already computed at the top level and each panel receives `available`, add `installable` as a prop to each panel type and thread it through.

Actually the simplest correct approach: the outer component has `data` in scope at lines ~606. At lines ~826, ~881, ~975 these are inside child panel functions. Thread `installable` prop through each panel.

Add `installable?: boolean` to each panel's props interface (DoclingPanel line ~364, MarkItDownPanel line ~810, PyMuPDF4LLMPanel line ~862, LiteParsePanel line ~955), then pass it from the call sites and forward it to `NotInstalledSection`.

Call sites (add prop):
```tsx
// DoclingPanel (around line 606):
<NotInstalledSection
  engineId="docling"
  title={t("Docling (local)")}
  onInstalled={onInstalled}
  installable={installable}
/>
// and in the parent:
<DoclingPanel installable={(data?.installable ?? []).includes("docling")} ... />

// MarkItDownPanel (around line 826):
<NotInstalledSection
  engineId="markitdown"
  title={t("markitdown")}
  onInstalled={onInstalled}
  installable={installable}
/>
// and in parent:
<MarkItDownPanel installable={(data?.installable ?? []).includes("markitdown")} ... />

// Similarly for pymupdf4llm and liteparse.
```

- [ ] **Step 3: Update e2e test**

Modify `web/tests/e2e/parser-installation.audit.ts`:
1. The mock already returns `installable: engines.slice(1)` which includes all 4 engines — no change needed there.
2. Change the assertion inside the loop from:
   ```ts
   await expect(page.getByRole("button", { name: "Download & install", exact: true })).toHaveCount(0);
   ```
   to:
   ```ts
   await expect(page.getByRole("button", { name: "Download & install", exact: true })).toBeVisible();
   await expect(page.getByRole("heading", { name: "Docker", exact: true })).not.toBeVisible();
   ```

- [ ] **Step 4: Run frontend type-check and e2e test**

Run: `cd web && npx tsc --noEmit` (or the project's type-check script)
Run: `npm run test:e2e web/tests/e2e/parser-installation.audit.ts`
Expected: Both pass.

- [ ] **Step 5: Commit**

```bash
git add web/features/settings/sections/DocumentParsingSettingsSection.tsx web/tests/e2e/parser-installation.audit.ts
git commit -m "feat(ui): one-click pip install for uninstalled parser engines

NotInstalledSection now shows a Download & install button (driven by the
existing useBackgroundJob /install endpoint) when the engine is in the
installable list. Offline Docker/source/wheel guidance is hidden in that
case. Updated the e2e audit test to assert the button is visible.

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```
