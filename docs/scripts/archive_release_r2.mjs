#!/usr/bin/env node
/**
 * Upload an archived release build of `docs/dist/` to Cloudflare R2 under
 * `v/<version>/...` and update the root `versions.json` manifest.
 *
 * Uses the Cloudflare R2 REST API directly with `CLOUDFLARE_API_TOKEN` and
 * `CLOUDFLARE_ACCOUNT_ID` — no extra npm dependencies or S3 keys required.
 *
 * Usage:
 *   node docs/scripts/archive_release_r2.mjs \
 *     --version 1.7.6 \
 *     --dir docs/dist \
 *     --bucket deeptutor-docs-archive
 */

import { readdir, readFile } from "node:fs/promises";
import path from "node:path";

const CONTENT_TYPES = {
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

function parseArgs(argv) {
  const args = { version: "", dir: "docs/dist", bucket: "deeptutor-docs-archive", concurrency: 12 };
  for (let i = 2; i < argv.length; i += 1) {
    const key = argv[i];
    const val = argv[i + 1];
    if (key === "--version" && val) {
      args.version = val.replace(/^v/i, "");
      i += 1;
    } else if (key === "--dir" && val) {
      args.dir = val;
      i += 1;
    } else if (key === "--bucket" && val) {
      args.bucket = val;
      i += 1;
    } else if (key === "--concurrency" && val) {
      args.concurrency = Math.max(1, Number.parseInt(val, 10) || 12);
      i += 1;
    }
  }
  if (!args.version || !/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$/.test(args.version)) {
    throw new Error(`Invalid or missing --version: "${args.version}"`);
  }
  return args;
}

function contentTypeFor(filePath) {
  const ext = path.extname(filePath).toLowerCase();
  return CONTENT_TYPES[ext] || "application/octet-stream";
}

function compareSemverDesc(a, b) {
  const pa = a.split(".").map((n) => Number.parseInt(n, 10));
  const pb = b.split(".").map((n) => Number.parseInt(n, 10));
  const len = Math.max(pa.length, pb.length);
  for (let i = 0; i < len; i += 1) {
    const na = Number.isNaN(pa[i]) ? -1 : pa[i];
    const nb = Number.isNaN(pb[i]) ? -1 : pb[i];
    if (na !== nb) return nb - na;
  }
  return b.localeCompare(a);
}

async function collectFiles(rootDir, currentDir = rootDir) {
  const entries = await readdir(currentDir, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const full = path.join(currentDir, entry.name);
    if (entry.isDirectory()) {
      files.push(...(await collectFiles(rootDir, full)));
    } else if (entry.isFile()) {
      const rel = path.relative(rootDir, full).split(path.sep).join("/");
      files.push({ full, rel });
    }
  }
  return files;
}

function r2ObjectUrl(accountId, bucket, key) {
  const encodedKey = key
    .split("/")
    .map((seg) => encodeURIComponent(seg))
    .join("/");
  return `https://api.cloudflare.com/client/v4/accounts/${accountId}/r2/buckets/${bucket}/objects/${encodedKey}`;
}

async function putObject(accountId, token, bucket, key, body, contentType) {
  const url = r2ObjectUrl(accountId, bucket, key);
  const res = await fetch(url, {
    method: "PUT",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": contentType,
    },
    body,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`R2 PUT ${key} failed (${res.status}): ${text}`);
  }
}

async function getVersionsManifest(accountId, token, bucket) {
  const url = r2ObjectUrl(accountId, bucket, "versions.json");
  const res = await fetch(url, {
    method: "GET",
    headers: { Authorization: `Bearer ${token}` },
  });
  if (res.status === 404) {
    return { latest: null, versions: [] };
  }
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`R2 GET versions.json failed (${res.status}): ${text}`);
  }
  const parsed = await res.json();
  return {
    latest: typeof parsed?.latest === "string" ? parsed.latest : null,
    versions: Array.isArray(parsed?.versions) ? parsed.versions.map(String) : [],
  };
}

async function main() {
  const { version, dir, bucket, concurrency } = parseArgs(process.argv);
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
  const token = process.env.CLOUDFLARE_API_TOKEN;
  if (!accountId || !token) {
    throw new Error("Missing CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_API_TOKEN.");
  }

  const files = await collectFiles(path.resolve(dir));
  console.log(`Uploading ${files.length} files to R2 bucket "${bucket}" under v/${version}/ ...`);

  let index = 0;
  let uploaded = 0;
  const workers = Array.from({ length: Math.min(concurrency, files.length) }, async () => {
    while (index < files.length) {
      const current = files[index];
      index += 1;
      const body = await readFile(current.full);
      const key = `v/${version}/${current.rel}`;
      await putObject(accountId, token, bucket, key, body, contentTypeFor(current.full));
      uploaded += 1;
      if (uploaded % 100 === 0 || uploaded === files.length) {
        console.log(`  Uploaded ${uploaded}/${files.length}`);
      }
    }
  });
  await Promise.all(workers);

  const manifest = await getVersionsManifest(accountId, token, bucket);
  const versionSet = new Set(manifest.versions);
  versionSet.add(version);
  const sorted = Array.from(versionSet).sort(compareSemverDesc);
  const nextManifest = {
    latest: sorted[0] || version,
    updatedAt: new Date().toISOString(),
    versions: sorted,
  };

  await putObject(
    accountId,
    token,
    bucket,
    "versions.json",
    JSON.stringify(nextManifest, null, 2) + "\n",
    "application/json; charset=utf-8",
  );
  console.log(`Updated versions.json: latest=${nextManifest.latest}, total=${nextManifest.versions.length}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
