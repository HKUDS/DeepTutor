/** Client-side checks for the KB source forms, matching the server's rules. */

/** Bounds of `AddWebSourceRequest.max_depth`. */
export const MIN_CRAWL_DEPTH = 1;
export const MAX_CRAWL_DEPTH = 5;
export const DEFAULT_CRAWL_DEPTH = 3;

/** The depth as a number, or null when it is not a whole number in range. */
export function parseCrawlDepth(value: string): number | null {
  const text = value.trim();
  if (!/^\d+$/.test(text)) return null;
  const depth = Number(text);
  return depth >= MIN_CRAWL_DEPTH && depth <= MAX_CRAWL_DEPTH ? depth : null;
}

/**
 * The owner/name the server stores for the text: the short form, or a
 * github.com URL with or without a trailing slash or `.git`. Not validated.
 */
export function gitHubRepoName(value: string): string {
  const repo = value.trim().replace(/\/+$/, "").replace(/\.git$/, "");
  const host = "github.com/";
  const at = repo.indexOf(host);
  return (at >= 0 ? repo.slice(at + host.length) : repo).replace(
    /^\/+|\/+$/g,
    "",
  );
}

/** Whether the text names one GitHub repository, in a form the server takes. */
export function isGitHubRepo(value: string): boolean {
  return /^[A-Za-z0-9][A-Za-z0-9_-]*\/(?!\.{1,2}$)[A-Za-z0-9._-]+$/.test(
    gitHubRepoName(value),
  );
}

/** Zotero user and group IDs are numbers, unlike usernames or group names. */
export function isZoteroLibraryId(value: string): boolean {
  return /^[0-9]+$/.test(value.trim());
}
