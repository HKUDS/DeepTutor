"use client";

import { notFound, usePathname } from "next/navigation";

/**
 * Settings lives only in the `@modal` slot: opened inside the app it leaves
 * the current page where it is, and opened directly it has none behind it.
 * Any other address without a page does not exist.
 */
export default function NoPage() {
  const pathname = usePathname();
  if (pathname !== "/settings" && !pathname?.startsWith("/settings/")) notFound();
  return null;
}
