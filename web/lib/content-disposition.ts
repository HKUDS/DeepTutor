/** Split only at parameter boundaries: a quoted name can itself contain `;` or `=`. */
function* dispositionParameters(header: string) {
  let quoted = false;
  let start = 0;
  for (let i = 0; i < header.length; i++) {
    if (quoted && header[i] === "\\") i++;
    else if (header[i] === '"') quoted = !quoted;
    else if (!quoted && header[i] === ";") {
      yield header.slice(start, i);
      start = i + 1;
    }
  }
  if (!quoted) yield header.slice(start);
}

/** Prefer the RFC 5987 filename, regardless of the order of the parameters. */
export function filenameFromDisposition(
  header: string | null,
  fallback = "export",
): string {
  if (!header) return fallback;
  let plain = "";
  for (const part of dispositionParameters(header)) {
    const equals = part.indexOf("=");
    if (equals < 0) continue;
    const key = part.slice(0, equals).trim().toLowerCase();
    const value = part.slice(equals + 1).trim();
    if (key === "filename*") {
      const encoded = /^(?:utf-8)?'[^']*'(.+)$/i.exec(value);
      if (encoded) {
        try {
          return decodeURIComponent(encoded[1]);
        } catch {
          // Invalid percent-encoding: keep looking for the plain parameter.
        }
      }
    } else if (key === "filename" && !plain) {
      const quoted = /^"((?:\\.|[^"\\])*)"$/.exec(value);
      if (quoted) plain = quoted[1].replace(/\\(.)/g, "$1").trim();
      else if (!value.includes('"')) plain = value;
    }
  }
  return plain || fallback;
}
