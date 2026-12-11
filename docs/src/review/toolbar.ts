import { changedBlocks, changedWords } from "./diff";
import type { ReviewBlock, ReviewChange } from "./diff";
import { reviewLabels } from "./labels";

type PageStatus = ReviewChange["type"] | "moved";
type Section = { id: string; title: string };
type Page = {
  route: string;
  status: PageStatus;
  title?: string;
  oldRoute?: string;
  sections: Section[];
  source?: string;
};
type SitePage = { hash: string; title: string };
type ReviewIndex = {
  available?: boolean;
  shared?: boolean;
  pages: Page[];
  routes?: Record<string, SitePage>;
};
type ReviewVersion = { pr: number; head: string; base: string; merge: string };
type ReviewContent = { current: ReviewBlock[]; base: ReviewBlock[] };

async function readJson<T>(url: string, optional = false): Promise<T | null> {
  const response = await fetch(url, { credentials: "omit" });
  if (optional && response.status === 404) return null;
  if (!response.ok) throw new Error(`Preview metadata returned ${response.status}`);
  // A missing Worker asset can be served as an HTML fallback.
  const type = response.headers.get("content-type");
  if (optional && type?.includes("text/html")) return null;
  return response.json() as Promise<T>;
}

function appendWordDiff(parent: HTMLElement | DocumentFragment, before: string, after: string, language: string) {
  for (const part of changedWords(before, after, language)) {
    if (part.type === "equal") {
      parent.append(part.text);
    } else {
      const mark = document.createElement(part.type === "added" ? "ins" : "del");
      mark.className = "docs-review-text";
      mark.textContent = part.text;
      parent.append(mark);
    }
  }
}

function inlineTextDiff(target: HTMLElement, change: Extract<ReviewChange, { type: "modified" }>, language: string) {
  const original = target.firstChild;
  if (
    target.childNodes.length !== 1 ||
    original?.nodeType !== Node.TEXT_NODE ||
    original.textContent !== change.current.text ||
    change.previous.text === change.current.text ||
    original.textContent.length > 4000 ||
    change.previous.text.length > 4000
  ) return null;

  const replacement = document.createElement("span");
  appendWordDiff(replacement, change.previous.text, change.current.text, language);
  target.replaceChild(replacement, original);
  return () => replacement.replaceWith(original);
}

function previousPages(index: ReviewIndex, previous: ReviewIndex): Page[] {
  if (!index.routes || !previous.routes) throw new Error("Missing preview route index");
  const routes = index.routes;
  const previousRoutes = previous.routes;
  const pages = new Map(index.pages.map((page) => [page.route, page]));
  const added = new Map(Object.entries(routes).filter(([route]) => !Object.hasOwn(previousRoutes, route)));
  const removed = new Map(Object.entries(previousRoutes).filter(([route]) => !Object.hasOwn(routes, route)));
  const compared: Page[] = [];
  for (const [route, current] of Object.entries(routes)) {
    const old = Object.hasOwn(previousRoutes, route) ? previousRoutes[route] : undefined;
    if (old && old.hash !== current.hash) {
      compared.push({ route, title: current.title, sections: [], status: "modified" });
    }
  }
  for (const [route, current] of added) {
    const oldRoute = pages.get(route)?.oldRoute;
    const moved = oldRoute && removed.has(oldRoute) ? oldRoute : undefined;
    if (moved) removed.delete(moved);
    compared.push({
      route, title: current.title, sections: [],
      ...(moved ? { status: "moved", oldRoute: moved } : { status: "added" }),
    });
  }
  for (const [route, old] of removed) {
    compared.push({ route, title: old.title, sections: [], status: "deleted" });
  }
  return compared;
}

function validRoute(value: string): boolean {
  return value.startsWith("/") && !value.startsWith("//") && value.endsWith("/") &&
    !/[?#\\]/.test(value) && !value.split("/").some((segment) => segment === ".." || segment === ".");
}

async function sourceLocation(url: string, path?: string): Promise<string> {
  if (!path?.startsWith("docs/src/content/docs/") || !crypto.subtle) return url;
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(path));
  return `${url}#diff-${Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, "0")).join("")}`;
}

function previousOrigin(url: string): string {
  const parsed = new URL(url);
  const current = location.hostname.split(".");
  // Published revisions share the same Cloudflare account. Allow local preview fixtures at the same origin.
  if (parsed.origin === location.origin) return parsed.origin;
  if (
    parsed.protocol !== "https:" || parsed.port || parsed.username || parsed.password ||
    !location.hostname.endsWith(".workers.dev") ||
    current.length < 4 ||
    parsed.hostname.split(".").slice(1).join(".") !== current.slice(1).join(".")
  ) throw new Error("Unexpected previous preview origin");
  return parsed.origin;
}

async function setupToolbar(root: HTMLElement) {
  const language = root.dataset.language === "zh" ? "zh" : "en";
  const labels = reviewLabels[language];
  const base = root.dataset.base ?? "";
  const versionNode = root.querySelector<HTMLElement>("[data-review-version]")!;
  const scope = root.querySelector<HTMLSelectElement>("[data-review-scope]")!;
  const pages = root.querySelector<HTMLSelectElement>("[data-review-pages]")!;
  const open = root.querySelector<HTMLButtonElement>("[data-review-open]")!;
  const toggle = root.querySelector<HTMLButtonElement>("[data-review-toggle]")!;
  const navigation = root.querySelector<HTMLElement>("[data-review-navigation]")!;
  const back = root.querySelector<HTMLButtonElement>("[data-review-back]")!;
  const next = root.querySelector<HTMLButtonElement>("[data-review-next]")!;
  const status = root.querySelector<HTMLElement>("[data-review-status]")!;
  const details = document.querySelector<HTMLDetailsElement>("#docs-review-details")!;
  const summary = details.querySelector<HTMLElement>("[data-review-summary]")!;
  const changes = details.querySelector<HTMLUListElement>("[data-review-changes]")!;
  const query = new URLSearchParams(location.search);
  const route = `${location.pathname.slice(base.length).replace(/\/+$/, "")}/`;
  const [version, index, previous] = await Promise.all([
    readJson<ReviewVersion>(`${base}/_preview/version.json`),
    readJson<ReviewIndex>(`${base}/_preview/diff.json`, true).catch(() => null),
    readJson<{ head: string; url: string; merge?: string }>(`${base}/_preview/previous.json`, true).catch(() => null),
  ]);
  if (!version) return;
  const sourceUrl = `https://github.com/HKUDS/DeepTutor/pull/${version.pr}/files`;
  const destinations = new Map<string, { url: string; source?: string }>();
  let prior: { origin: string; head: string; merge: string; index: ReviewIndex } | undefined;
  let previousRequest: Promise<typeof prior> | undefined;
  let currentContent: Promise<ReviewContent | null> | undefined;
  let rendered: { target: HTMLElement; openDetails?: boolean }[] = [];
  let restoreText: (() => void)[] = [];
  let active = -1;
  let shown = false;
  let request = 0;

  root.hidden = false;
  // The option can be present for an earlier deployment that has already expired.
  scope.options[1].disabled = !previous || !index?.routes;
  if (query.get("compare") === "previous" && !scope.options[1].disabled) scope.value = "previous";

  function getPrevious() {
    if (!previous || !index?.routes) return Promise.resolve(undefined);
    return previousRequest ??= (async () => {
      const origin = previousOrigin(previous.url);
      const [oldVersion, oldIndex] = await Promise.all([
        readJson<ReviewVersion>(`${origin}/_preview/version.json`),
        readJson<ReviewIndex>(`${origin}/_preview/diff.json`),
      ]);
      if (oldVersion?.pr !== version?.pr || oldVersion?.head !== previous.head ||
        (previous.merge && oldVersion?.merge !== previous.merge) || !oldIndex?.routes) {
        throw new Error("Previous deployment does not match this PR");
      }
      return { origin, head: previous.head, merge: oldVersion.merge, index: oldIndex };
    })().catch(() => {
      previousRequest = undefined;
      return undefined;
    });
  }

  function listPages(entries: Page[]) {
    destinations.clear();
    pages.replaceChildren(new Option(labels.pickPage, ""));
    for (const page of entries) {
      if (!validRoute(page.route)) continue;
      let destination = sourceUrl;
      if (page.status === "deleted") {
        if (scope.value === "previous" && prior) {
          destination = `${prior.origin}${page.route}`;
        }
      } else {
        const search = new URLSearchParams({ review: "1" });
        if (scope.value === "previous") search.set("compare", "previous");
        const anchor = page.sections[0]?.id;
        destination = `${base}${page.route}?${search}${anchor ? `#${encodeURIComponent(anchor)}` : ""}`;
      }
      const title = page.title || page.route;
      const locale = page.route === "/zh-cn/" || page.route.startsWith("/zh-cn/") ? "简中" : "EN";
      destinations.set(page.route, {
        url: destination,
        source: destination === sourceUrl ? page.source : undefined,
      });
      pages.add(new Option(`[${locale}] ${title} · ${labels[page.status]}`, page.route));
    }
    if (destinations.has(route)) pages.value = route;
    pages.disabled = !destinations.size;
    open.disabled = !pages.value;
  }

  function resetChanges() {
    for (const { target } of rendered) {
      delete target.dataset.reviewHighlight;
      delete target.dataset.reviewActive;
    }
    for (const restore of restoreText) restore();
    restoreText = [];
    rendered = [];
    active = -1;
    navigation.hidden = true;
    details.hidden = true;
    details.open = false;
    changes.replaceChildren();
  }

  function jump(direction: number) {
    if (!rendered.length) return;
    if (active >= 0) delete rendered[active].target.dataset.reviewActive;
    active = active === -1 && direction < 0
      ? rendered.length - 1
      : (active + direction + rendered.length) % rendered.length;
    const { target, openDetails } = rendered[active];
    if (openDetails) details.open = true;
    target.dataset.reviewActive = "";
    target.scrollIntoView({ block: "center" });
    status.textContent = `${active + 1} / ${rendered.length}`;
  }

  function showChanges(differences: ReviewChange[]) {
    const blocks = new Map(
      Array.from(document.querySelectorAll<HTMLElement>("[data-review-block]"), (element) =>
        [element.dataset.reviewBlock, element] as const
      )
    );
    for (const change of differences) {
      const shortened = (text: string) => text.length > 1000 ? `${text.slice(0, 1000)}…` : text;
      const block = change.type === "deleted" ? change.previous : change.current;
      const element = change.type === "deleted" ? undefined : blocks.get(block.id);
      const entry = document.createElement("li");
      entry.className = "docs-review-change";
      const name = document.createElement("strong");
      name.textContent = `${labels[change.type]}${block.title ? ` · ${block.title}` : ""}`;
      entry.append(name, " ");
      if (element) {
        element.dataset.reviewHighlight = change.type;
        rendered.push({ target: element });
      }
      if (change.type === "deleted") {
        const text = document.createElement("del");
        text.className = "docs-review-text";
        text.textContent = shortened(block.text);
        entry.append(text);
      } else if (change.type === "modified") {
        const restore = element && inlineTextDiff(element, change, language);
        if (restore) restoreText.push(restore);
        if (change.previous.text !== change.current.text) {
          appendWordDiff(entry, shortened(change.previous.text), shortened(change.current.text), language);
        } else {
          entry.append(labels.markup);
          const source = document.createElement("a");
          source.href = sourceUrl;
          source.textContent = labels.source;
          entry.append(" ", source);
        }
        if (JSON.stringify(change.previous.links ?? []) !== JSON.stringify(change.current.links ?? [])) {
          entry.append(` ${labels.links} · ${change.previous.links?.join(", ") || "—"} → ${change.current.links?.join(", ") || "—"}`);
        }
      } else {
        entry.append(shortened(block.text));
      }
      changes.append(entry);
      if (!element) rendered.push({ target: entry, openDetails: true });
    }
    summary.textContent = `${labels.details} (${differences.length})`;
    details.hidden = !differences.length;
    navigation.hidden = !rendered.length;
  }

  function setStatus(message: string, includeShared = true) {
    status.textContent = [message, includeShared && index?.shared && labels.shared].filter(Boolean).join(" ");
  }

  async function refresh() {
    const attempt = ++request;
    resetChanges();
    const comparePrevious = scope.value === "previous";
    const compared = comparePrevious ? await getPrevious() : undefined;
    if (attempt !== request) return;
    prior = compared;
    const sameHead = compared?.head === version.head;
    const comparedSha = sameHead ? compared?.merge : compared?.head ?? version.base;
    const currentSha = sameHead ? version.merge : version.head;
    versionNode.textContent = [comparedSha?.slice(0, 8), currentSha.slice(0, 8)].filter(Boolean).join(" → ");
    if (comparePrevious && !compared) {
      listPages([]);
      setStatus(labels.previousUnavailable, false);
      return;
    }
    const entries = index && compared ? previousPages(index, compared.index) : index?.pages ?? [];
    listPages(entries);
    if (!index || (index.available === false && !comparePrevious)) {
      setStatus(labels.unavailable);
      return;
    }
    setStatus("");
    if (!shown) return;
    const page = entries.find((entry) => entry.route === route && entry.status !== "deleted");
    if (!page) {
      setStatus(labels.noChanges);
      return;
    }
    try {
      currentContent ??= readJson<ReviewContent>(`${base}${route}__review.json`);
      const precedingRoute = page.oldRoute ?? route;
      const [content, oldContent] = await Promise.all([
        currentContent,
        compared && page.status !== "added"
          ? readJson<ReviewContent>(`${compared.origin}${precedingRoute}__review.json`)
          : null,
      ]);
      if (attempt !== request) return;
      if (!content) throw new Error("Missing page comparison");
      const oldBlocks = compared ? oldContent?.current ?? [] : content.base;
      const differences = changedBlocks(oldBlocks, content.current);
      showChanges(differences);
      if (!differences.length) setStatus(labels.noChanges);
    } catch {
      currentContent = undefined;
      if (attempt === request) setStatus(labels.unavailable);
    }
  }

  if (!index || index.available === false) {
    const item = document.createElement("a");
    item.href = sourceUrl;
    item.textContent = labels.source;
    status.after(item);
  }
  pages.addEventListener("change", () => { open.disabled = !pages.value; });
  open.addEventListener("click", async () => {
    const destination = destinations.get(pages.value);
    if (!destination) return;
    const url = await sourceLocation(destination.url, destination.source).catch(() => destination.url);
    location.assign(url);
  });
  scope.addEventListener("change", () => { void refresh(); });
  toggle.addEventListener("click", () => {
    shown = !shown;
    toggle.setAttribute("aria-pressed", String(shown));
    toggle.textContent = shown ? labels.hide : labels.show;
    void refresh();
  });
  back.addEventListener("click", () => jump(-1));
  next.addEventListener("click", () => jump(1));
  if (query.get("review") === "1") toggle.click();
  else await refresh();
}

for (const root of document.querySelectorAll<HTMLElement>("docs-review")) {
  void setupToolbar(root).catch((error) => {
    console.warn("Could not load the docs preview toolbar", error);
  });
}
