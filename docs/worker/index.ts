interface Env {
  ASSETS: { fetch(request: Request): Promise<Response> };
  DOCS_ARCHIVE?: R2Bucket;
}

interface R2Bucket {
  get(key: string): Promise<R2ObjectBody | null>;
}

interface R2ObjectBody {
  body: ReadableStream;
  httpEtag?: string;
  httpMetadata?: {
    contentType?: string;
    cacheControl?: string;
  };
}

const CONTENT_TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".mjs": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".xml": "application/xml; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".webp": "image/webp",
  ".ico": "image/x-icon",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
  ".ttf": "font/ttf",
  ".txt": "text/plain; charset=utf-8",
  ".yaml": "text/yaml; charset=utf-8",
  ".yml": "text/yaml; charset=utf-8",
  ".wasm": "application/wasm",
  ".pf_meta": "application/octet-stream",
  ".pf_fragment": "application/octet-stream",
  ".pf_index": "application/octet-stream",
  ".pagefind": "application/octet-stream",
};

const SAFE_VERSION_RE = /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$/;

function inferContentType(key: string, fallback?: string): string {
  if (fallback) return fallback;
  const dot = key.lastIndexOf(".");
  if (dot >= 0) {
    const ext = key.slice(dot).toLowerCase();
    if (CONTENT_TYPES[ext]) return CONTENT_TYPES[ext];
  }
  return "application/octet-stream";
}

function cacheControlFor(key: string): string {
  if (key.includes("/_astro/")) {
    return "public, max-age=31536000, immutable";
  }
  if (key.endsWith(".html") || key.endsWith(".json")) {
    return "public, max-age=300";
  }
  return "public, max-age=86400";
}

function r2Response(
  obj: R2ObjectBody,
  key: string,
  status = 200,
  method = "GET",
): Response {
  const headers = new Headers();
  headers.set("Content-Type", inferContentType(key, obj.httpMetadata?.contentType));
  headers.set("Cache-Control", obj.httpMetadata?.cacheControl || cacheControlFor(key));
  if (obj.httpEtag) {
    headers.set("ETag", obj.httpEtag);
  }
  return new Response(method === "HEAD" ? null : obj.body, { status, headers });
}

async function handleVersionsJson(env: Env, method: string): Promise<Response> {
  if (env.DOCS_ARCHIVE) {
    const obj = await env.DOCS_ARCHIVE.get("versions.json");
    if (obj) {
      const headers = new Headers();
      headers.set("Content-Type", "application/json; charset=utf-8");
      headers.set("Cache-Control", "public, max-age=60");
      if (obj.httpEtag) headers.set("ETag", obj.httpEtag);
      return new Response(method === "HEAD" ? null : obj.body, { status: 200, headers });
    }
  }
  const empty = JSON.stringify({ latest: null, versions: [] });
  return new Response(method === "HEAD" ? null : empty, {
    status: 200,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "public, max-age=60",
    },
  });
}

async function handleArchivedPath(
  request: Request,
  url: URL,
  env: Env,
): Promise<Response> {
  if (!env.DOCS_ARCHIVE) {
    return env.ASSETS.fetch(request);
  }

  // Match `/v/<version>` or `/v/<version>/<rest>`
  const match = url.pathname.match(/^\/v\/([^/]+)(\/.*)?$/);
  if (!match) {
    return env.ASSETS.fetch(request);
  }

  const version = match[1];
  const rest = match[2];
  if (!SAFE_VERSION_RE.test(version)) {
    return new Response("Invalid version", { status: 400 });
  }

  // Canonicalize `/v/1.7.5` -> `/v/1.7.5/`
  if (!rest) {
    const target = new URL(url.toString());
    target.pathname = `/v/${version}/`;
    return Response.redirect(target.toString(), 301);
  }

  const normalizedRest = rest.replace(/^\/+/, "");
  if (normalizedRest.includes("..")) {
    return new Response("Invalid path", { status: 400 });
  }

  const prefix = `v/${version}/`;
  const candidates: string[] = [];
  if (normalizedRest === "" || normalizedRest.endsWith("/")) {
    candidates.push(`${prefix}${normalizedRest}index.html`);
  } else {
    const lastSegment = normalizedRest.slice(normalizedRest.lastIndexOf("/") + 1);
    if (lastSegment.includes(".")) {
      candidates.push(`${prefix}${normalizedRest}`);
    } else {
      candidates.push(`${prefix}${normalizedRest}/index.html`);
      candidates.push(`${prefix}${normalizedRest}`);
    }
  }

  for (const key of candidates) {
    const obj = await env.DOCS_ARCHIVE.get(key);
    if (obj) {
      return r2Response(obj, key, 200, request.method);
    }
  }

  const notFound = await env.DOCS_ARCHIVE.get(`${prefix}404.html`);
  if (notFound) {
    return r2Response(notFound, `${prefix}404.html`, 404, request.method);
  }
  return new Response(`Archived docs page not found for ${version}`, {
    status: 404,
    headers: { "Content-Type": "text/plain; charset=utf-8" },
  });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    if (request.method !== "GET" && request.method !== "HEAD") {
      return env.ASSETS.fetch(request);
    }

    const url = new URL(request.url);
    if (url.pathname === "/versions.json") {
      return handleVersionsJson(env, request.method);
    }
    if (url.pathname === "/v" || url.pathname.startsWith("/v/")) {
      return handleArchivedPath(request, url, env);
    }
    return env.ASSETS.fetch(request);
  },
};
