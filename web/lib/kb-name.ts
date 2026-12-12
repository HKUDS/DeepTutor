/**
 * The client-side half of knowledge-base name validation.
 *
 * The backend is the authority — `deeptutor/knowledge/naming.py` rejects the
 * same set, and every `register_*` method calls it, so nothing depends on
 * this file being reached. It exists so the rule arrives as a hint under the
 * field the user is typing in, instead of as an English 400 after they press
 * Create.
 *
 * Keep the set in step with `_FORBIDDEN_CHARS` in that module. The backend
 * also NFC-normalizes the name, counts Unicode code points rather than UTF-16
 * units, and rejects control characters; this file mirrors all three so the
 * hint cannot accept a name the server refuses (or refuse one it accepts).
 */
export const KB_NAME_FORBIDDEN_CHARS = '<>:"/\\|?*#%';

export const KB_NAME_MAX_LENGTH = 120;

/** Mirror Python str.strip(), including separators U+001C..U+001F. */
export function normalizeKbName(name: string): string {
  const chars = [...name.normalize("NFC")];
  const isSpace = (ch: string) => {
    const code = ch.charCodeAt(0);
    return (code >= 0x1c && code <= 0x1f) || /\p{White_Space}/u.test(ch);
  };
  let start = 0;
  let end = chars.length;
  while (start < end && isSpace(chars[start])) start++;
  while (start < end && isSpace(chars[end - 1])) end--;
  return chars.slice(start, end).join("");
}

function isControlCharacter(ch: string): boolean {
  const code = ch.codePointAt(0) ?? 0;
  return code <= 0x1f || code === 0x7f;
}

/**
 * Returns the offending characters, in the order the backend reports them, or
 * an empty array when the name is acceptable.
 */
export function forbiddenKbNameChars(name: string): string[] {
  const found = new Set(
    [...name.normalize("NFC")].filter((ch) =>
      KB_NAME_FORBIDDEN_CHARS.includes(ch),
    ),
  );
  return [...found].sort();
}

export function isValidKbName(name: string): boolean {
  const normalized = normalizeKbName(name);
  if (!normalized || normalized === "." || normalized === "..") return false;
  // Python's len() counts code points, not UTF-16 code units: 120 emoji are
  // 120 characters to the backend and 240 to naive string.length.
  if ([...normalized].length > KB_NAME_MAX_LENGTH) return false;
  if ([...normalized].some(isControlCharacter)) return false;
  return forbiddenKbNameChars(normalized).length === 0;
}
