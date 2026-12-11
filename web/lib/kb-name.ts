/**
 * The client-side half of knowledge-base name validation.
 *
 * The backend is the authority — `deeptutor/knowledge/naming.py` rejects the
 * same set, and every `register_*` method calls it, so nothing depends on
 * this file being reached. It exists so the rule arrives as a hint under the
 * field the user is typing in, instead of as an English 400 after they press
 * Create.
 *
 * Keep the set in step with `_FORBIDDEN_CHARS` in that module.
 */
export const KB_NAME_FORBIDDEN_CHARS = '<>:"/\\|?*#%';

export const KB_NAME_MAX_LENGTH = 120;

/** Backend `_CONTROL_CHARS`; a mono-line input rarely carries them, but paste can. */
const KB_NAME_CONTROL_CHARS = /[\x00-\x1f\x7f]/;

/**
 * Returns the offending characters, in the order the backend reports them, or
 * an empty array when the name is acceptable.
 */
export function forbiddenKbNameChars(name: string): string[] {
  const found = new Set(
    [...name].filter((ch) => KB_NAME_FORBIDDEN_CHARS.includes(ch)),
  );
  return [...found].sort();
}

export function isValidKbName(name: string): boolean {
  // Match `validate_knowledge_base_name`: NFC first, then trim, then count
  // Unicode code points. `trimmed.length` is UTF-16 units, so an emoji-heavy
  // name was rejected here while the backend accepted it.
  const normalized = name.normalize("NFC").trim();
  if (!normalized || normalized === "." || normalized === "..") return false;
  if ([...normalized].length > KB_NAME_MAX_LENGTH) return false;
  if (KB_NAME_CONTROL_CHARS.test(normalized)) return false;
  return forbiddenKbNameChars(normalized).length === 0;
}
