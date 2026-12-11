/** Read the RFC 5987 filename first to preserve non-ASCII names. */
export function filenameFromDisposition(
  header: string | null,
  fallback = "export",
): string {
  if (!header) return fallback;
  const encoded =
    /filename\*\s*=\s*([^']*)'([^']*)'([^;]+)/i.exec(header);
  if (encoded?.[3] && (!encoded[1] || encoded[1].toLowerCase() === "utf-8")) {
    try {
      return decodeURIComponent(encoded[3].trim());
    } catch {
      // Malformed percent-encoding — fall through to the plain form.
    }
  }

  // A quoted filename is a complete value: `;` inside it separates nothing.
  // Match the quoted form before the unquoted one so `filename="a;b.txt"`
  // is not cut at the semicolon.
  const quoted = /filename\s*=\s*"((?:\\.|[^"\\])*)"/i.exec(header);
  if (quoted?.[1] !== undefined) {
    const value = quoted[1].replace(/\\([\s\S])/g, "$1").trim();
    return value || fallback;
  }

  // `filename\s*=` deliberately does not match `filename*=`: that parameter
  // has its own RFC 5987 path above.
  const plain = /filename\s*=\s*([^;]+)/i.exec(header);
  const value = plain?.[1]?.trim();
  return value && !value.startsWith('"') ? value : fallback;
}
