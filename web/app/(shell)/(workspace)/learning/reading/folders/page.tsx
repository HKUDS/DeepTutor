import { redirect } from "next/navigation";
import { READING_HOME } from "@/lib/learning-routes";

/**
 * `/learning/reading/folders` has no index of its own: without this page the
 * `[workspaceId]` route would treat "folders" as a collection id and show a
 * raw "reading workspace 'folders' not found" error. A folder is only ever
 * visited by id, so the bare path returns to the library.
 */
export default async function ReadingFoldersPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const incoming = await searchParams;
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(incoming)) {
    if (typeof value === "string") query.set(key, value);
  }
  redirect(READING_HOME + (query.size ? `?${query}` : ""));
}
