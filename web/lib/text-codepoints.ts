/**
 * UTF-16 safe slicing for user-visible text.
 *
 * JavaScript strings are indexed in UTF-16 code units. A naive `slice` can
 * cut between the two halves of a surrogate pair, leaving an unpaired high
 * surrogate at the end of a quote. That becomes U+FFFD when encoded as UTF-8,
 * and a stored W3C selector can no longer be re-anchored.
 */

function isHighSurrogate(code: number): boolean {
  return code >= 0xd800 && code <= 0xdbff;
}

function isLowSurrogate(code: number): boolean {
  return code >= 0xdc00 && code <= 0xdfff;
}

/** Slice by UTF-16 indices, moving the edges off a split surrogate pair. */
export function sliceAtCodePointBoundaries(
  value: string,
  from: number,
  to: number,
): string {
  let start = Math.max(0, Math.min(value.length, from));
  let end = Math.max(start, Math.min(value.length, to));

  // Starting on a low surrogate would begin halfway through a pair; start
  // after it instead.
  if (
    start > 0 &&
    start < value.length &&
    isLowSurrogate(value.charCodeAt(start)) &&
    isHighSurrogate(value.charCodeAt(start - 1))
  ) {
    start += 1;
  }

  // Ending on a high surrogate would leave the pair's other half behind.
  if (
    end > start &&
    end < value.length &&
    isHighSurrogate(value.charCodeAt(end - 1)) &&
    isLowSurrogate(value.charCodeAt(end))
  ) {
    end -= 1;
  }

  return start >= end ? "" : value.slice(start, end);
}

export function truncateAtCodePointBoundary(
  value: string,
  maxLength: number,
): string {
  return sliceAtCodePointBoundaries(value, 0, maxLength);
}
