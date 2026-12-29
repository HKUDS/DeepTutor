import { expect, test, type Page } from "@playwright/test";

const settingsUi = {
  theme: "snow",
  language: "en",
  response_language: "en",
  chat_response_timeout: 321,
  code_block_theme: "github",
  code_block_show_line_numbers: true,
  code_block_wrap_long_lines: true,
};

const chunking = { chunk_size: 512, chunk_overlap: 50, parse_engine: "text_only" };
const indexingParams = {
  kb_name: "quantum-notes",
  supported: true,
  provider: "llamaindex",
  overrides: {},
  global: chunking,
  effective: chunking,
  published: null,
  has_index: false,
  reindex_recommended: false,
  limits: { chunk_size_min: 64, chunk_size_max: 8192 },
  parse_engines: ["text_only", "mineru"],
};

const documentParsing = {
  engine: "mineru",
  image_description_model: null,
  engines: {
    text_only: {},
    mineru: {
      mode: "local",
      api_base_url: "https://mineru.net",
      local_cli_path: "",
      model_download_source: "huggingface",
      model_download_endpoint: "",
      model_version: "pipeline",
      language: "auto",
      enable_formula: true,
      enable_table: true,
      is_ocr: false,
      allow_local_model_download: false,
    },
    docling: {},
    markitdown: {},
    pymupdf4llm: {},
    liteparse: {},
    tika: {},
  },
  available_engines: [
    { id: "text_only", name: "Text-only", description: "Plain text.", needs_local_models: false, available: true },
    { id: "mineru", name: "MinerU", description: "Multimodal parsing.", needs_local_models: true, available: true },
  ],
  readiness: { text_only: { ready: true, reason: "ready", message: "" }, mineru: { ready: true, reason: "ready", message: "" } },
  installable: [],
  mineru: { api_token_set: false },
};

const mineru = {
  settings: {
    version: 1,
    mode: "local",
    api_base_url: "https://mineru.net",
    local_cli_path: "",
    model_download_source: "huggingface",
    model_download_endpoint: "",
    model_version: "pipeline",
    language: "auto",
    enable_formula: true,
    enable_table: true,
    is_ocr: false,
    allow_local_model_download: false,
  },
  api_token_set: false,
  local_cli: { found: false, command: "mineru", path: "" },
};

const kb = {
  id: "account:kb:quantum-notes",
  name: "quantum-notes",
  is_default: true,
  status: "ready",
  statistics: { rag_provider: "llamaindex", status: "ready", raw_documents: 2 },
  metadata: { rag_provider: "llamaindex", last_updated: "2026-11-28T16:42:00" },
};

const files = [
  { name: "lecture-01.pdf", type: "file", size: 3481920, modified: 1764400000 },
  { name: "notes/week-01.md", type: "file", size: 18422, modified: 1764400300 },
  { name: "notes", type: "folder" },
];

async function mockApi(page: Page) {
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    const kbMatch = path.match(/^\/api\/knowledge-bases\/([^/]+)\/(files|indexing-run|indexing-params)$/);
    if (kbMatch) {
      if (kbMatch[2] === "files") return json({ files });
      if (kbMatch[2] === "indexing-params") return json(indexingParams);
      return json({ run: null });
    }
    switch (path) {
      case "/api/auth/status":
        return json({ enabled: false, authenticated: true, is_admin: true, role: "admin", preset: null });
      case "/api/settings":
      case "/api/settings/ui":
        return json({ ui: settingsUi });
      case "/api/settings/draft":
        return json({ draft: null });
      case "/api/settings/document-parsing":
        return json(documentParsing);
      case "/api/settings/mineru":
        return json(mineru);
      case "/api/settings/llm-options":
        return json({ active: null, options: [] });
      case "/api/settings/workspace/registrations":
        return json({ workspaces: [] });
      case "/api/settings/display":
      case "/api/capabilities/registered":
        return json({});
      case "/api/system/status":
        return json({ backend: { status: "online" }, llm: { status: "ready" }, embeddings: { status: "ready" }, search: { status: "disabled" } });
      case "/api/modules":
        return json({ modules: [] });
      case "/api/sessions":
        return json({ sessions: [] });
      case "/api/mastery-paths/topics/index":
        return json({ topics: [] });
      case "/api/knowledge-bases/list":
        return json({ knowledge_bases: [kb] });
      case "/api/knowledge-bases/rag-providers":
        return json({ providers: [{ id: "llamaindex", name: "LlamaIndex", description: "Vector search.", configured: true }] });
      case "/api/knowledge-bases/supported-file-types":
        return json({ extensions: [".pdf", ".md"], accept: ".pdf,.md", allow_any_extension: false, max_file_size_bytes: 209715200 });
      default:
        return json({});
    }
  });
  await page.route("**/workspaces/index*", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ collections: [] }) }),
  );
}

test("document parsing controls expose their setting names", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockApi(page);
  await page.goto("/settings/knowledge");
  await expect(page.getByRole("heading", { name: "Document Parsing" })).toBeVisible();

  await expect(page.getByRole("switch", { name: "Allow automatic model download" })).toHaveAttribute("aria-checked", "false");
  await expect(page.getByRole("switch", { name: "Extract formulas" })).toHaveAttribute("aria-checked", "true");
  await expect(page.getByRole("switch", { name: "Extract tables" })).toHaveAttribute("aria-checked", "true");
  await expect(page.getByRole("switch", { name: "Force OCR" })).toHaveAttribute("aria-checked", "false");
  await expect(page.getByRole("combobox", { name: "Download source" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Download models: Type" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Model version" })).toBeVisible();

  // Tooltip descriptions are portalled: a role=tooltip may not sit inside a tablist.
  await expect(page.locator('[role="tablist"] [role="tooltip"]')).toHaveCount(0);
});

test("knowledge tabs support roving focus and keyboard selection", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockApi(page);
  await page.goto("/knowledge-bases");
  await expect(page.getByText("quantum-notes", { exact: true }).first()).toBeVisible();

  const bases = page.getByRole("tab", { name: /Knowledge bases/ });
  const engines = page.getByRole("tab", { name: /Knowledge engines/ });
  await expect(bases).toHaveAttribute("tabindex", "0");
  await expect(engines).toHaveAttribute("tabindex", "-1");
  await expect(engines).not.toHaveAttribute("aria-controls");

  await bases.focus();
  await page.keyboard.press("ArrowRight");
  await expect(engines).toBeFocused();
  await expect(page.locator("#knowledge-engines-panel")).toBeVisible();

  await page.keyboard.press("Home");
  await expect(bases).toBeFocused();
  await expect(page.locator("#knowledge-bases-panel")).toBeVisible();
});

test.describe("mobile knowledge detail", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("stacks the file list above a full-width preview and keeps 32px tools", async ({ page }) => {
    await mockApi(page);
    await page.goto("/knowledge-bases/quantum-notes");
    await expect(page.getByText("lecture-01.pdf", { exact: true })).toBeVisible();

    const fileList = page.locator("main aside").filter({ hasText: "Files" }).first();
    const box = await fileList.boundingBox();
    expect(box?.width).toBeGreaterThan(300);
    expect(box?.height).toBeLessThan(420);

    const newFolder = await page.getByRole("button", { name: "New folder" }).boundingBox();
    expect(newFolder?.width).toBeGreaterThanOrEqual(32);
    expect(newFolder?.height).toBeGreaterThanOrEqual(32);

    const sectionPicker = page.getByRole("button", { name: /Section.*Files/ });
    await expect(sectionPicker).toBeVisible();
    await sectionPicker.click();
    const sheet = page.getByRole("dialog");
    await sheet.getByRole("button", { name: "Settings", exact: true }).click();
    await expect(page.getByRole("button", { name: /Section.*Settings/ })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  });
});
