/**
 * Deterministic formula key normalization & synchronous UTF-8 SHA-1 hashing.
 *
 * Keep normalization rules in exact lockstep with
 * `deeptutor/services/math_verify/formula_key.py` so backend verification items
 * and frontend KaTeX AST wrappers derive identical 16-hex-char keys.
 */

const STYLE_COMMANDS_RE =
  /\\(?:displaystyle|textstyle|scriptstyle|scriptscriptstyle)(?![A-Za-z])/g;
const SIZING_COMMANDS_RE =
  /\\(?:left|right|bigl|bigr|Bigl|Bigr|biggl|biggr|Biggl|Biggr|middle)(?:\s*\.)?(?![A-Za-z])/g;
const SPACING_COMMANDS_RE =
  /\\[,;:!]|\\(?:quad|qquad|enspace|thinspace|medspace|thickspace)(?![A-Za-z])/g;
const TAG_COMMAND_RE =
  /\\(?:notag|nonumber)(?![A-Za-z])|\\tag\*?\s*\{[^{}]*\}/g;
const WHITESPACE_RE = /\s+/g;
const OP_SPACE_RE = /\s*([=<>+\-*/^_,;:()[\]{}|&])\s*/g;

const RELATION_TOKEN_RE =
  /=|<|>|\\(?:ne|neq|le|leq|leqslant|ge|geq|geqslant|lt|gt)(?![A-Za-z])/;

const STANDALONE_OP_RE =
  /^(?:[<>!]?=|[<>]|=>|<=>|\\(?:ne|neq|le|leq|leqslant|ge|geq|geqslant|lt|gt))$/;
const GROUP_SEPARATOR_RE =
  /(?:[,;，；]|\\q?quad(?![A-Za-z]))(?:\s|\\[,;:!]|\\q?quad(?![A-Za-z]))*/;
const SIMPLE_DEF_HEAD_RE =
  /^([A-Za-z]|\\(?:alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|vartheta|iota|kappa|lambda|mu|nu|xi|rho|sigma|tau|upsilon|phi|varphi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Xi|Sigma|Upsilon|Phi|Psi|Omega)|[A-Za-z]+(?=\())(?:_(?:\{[^{}]+\}|[A-Za-z0-9]))?(?:\([A-Za-z_]+(?:,[A-Za-z_]+)*\))?=([^=<>]+)$/;

export function normalizeTexForKey(tex: string): string {
  let s = String(tex ?? "").trim();
  if (!s) return "";
  s = s.replace(TAG_COMMAND_RE, "");
  s = s.replace(STYLE_COMMANDS_RE, "");
  s = s.replace(SIZING_COMMANDS_RE, "");
  s = s.replace(SPACING_COMMANDS_RE, " ");
  s = s.replace(WHITESPACE_RE, " ").trim();
  s = s.replace(OP_SPACE_RE, "$1");
  return s;
}

/**
 * Pure synchronous SHA-1 over UTF-8 bytes (FIPS 180-4).
 * Used strictly as a content-addressing key inside synchronous rehype AST passes.
 */
function sha1Hex(input: string): string {
  const bytes = new TextEncoder().encode(input);
  const bitLen = bytes.length * 8;
  // Pad message: 0x80 followed by zeros, then 64-bit big-endian bit length
  const totalLen = (((bytes.length + 8) >> 6) + 1) << 6;
  const buf = new Uint8Array(totalLen);
  buf.set(bytes);
  buf[bytes.length] = 0x80;
  const view = new DataView(buf.buffer);
  view.setUint32(totalLen - 8, Math.floor(bitLen / 0x100000000), false);
  view.setUint32(totalLen - 4, bitLen >>> 0, false);

  let h0 = 0x67452301;
  let h1 = 0xefcdab89;
  let h2 = 0x98badcfe;
  let h3 = 0x10325476;
  let h4 = 0xc3d2e1f0;
  const w = new Uint32Array(80);

  for (let offset = 0; offset < totalLen; offset += 64) {
    for (let i = 0; i < 16; i += 1) {
      w[i] = view.getUint32(offset + i * 4, false);
    }
    for (let i = 16; i < 80; i += 1) {
      const n = w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16];
      w[i] = ((n << 1) | (n >>> 31)) >>> 0;
    }

    let a = h0;
    let b = h1;
    let c = h2;
    let d = h3;
    let e = h4;

    for (let i = 0; i < 80; i += 1) {
      let f = 0;
      let k = 0;
      if (i < 20) {
        f = (b & c) | (~b & d);
        k = 0x5a827999;
      } else if (i < 40) {
        f = b ^ c ^ d;
        k = 0x6ed9eba1;
      } else if (i < 60) {
        f = (b & c) | (b & d) | (c & d);
        k = 0x8f1bbcdc;
      } else {
        f = b ^ c ^ d;
        k = 0xca62c1d6;
      }
      const temp =
        ((((a << 5) | (a >>> 27)) >>> 0) + (f >>> 0) + e + k + w[i]) >>> 0;
      e = d;
      d = c;
      c = ((b << 30) | (b >>> 2)) >>> 0;
      b = a;
      a = temp;
    }

    h0 = (h0 + a) >>> 0;
    h1 = (h1 + b) >>> 0;
    h2 = (h2 + c) >>> 0;
    h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0;
  }

  const hex = (n: number) => n.toString(16).padStart(8, "0");
  return `${hex(h0)}${hex(h1)}${hex(h2)}${hex(h3)}${hex(h4)}`;
}

export function computeFormulaKey(tex: string): string {
  const canonical = normalizeTexForKey(tex);
  if (!canonical) return "";
  return sha1Hex(canonical).slice(0, 16);
}

/**
 * Heuristic used only while `status` is `pending` / `running` so plain variables
 * like `$x$` or obvious assignments `$k = 1$` don't flash a loading spinner.
 */
export function looksLikeVerifiableRelationTex(tex: string): boolean {
  const trimmed = normalizeTexForKey(tex);
  if (!RELATION_TOKEN_RE.test(trimmed) || STANDALONE_OP_RE.test(trimmed))
    return false;
  if (isSimpleAssignment(trimmed)) return false;
  const parts = tex.split(GROUP_SEPARATOR_RE);
  return (
    parts.length === 1 ||
    !parts.every((part) => isSimpleAssignment(normalizeTexForKey(part)))
  );
}

function isSimpleAssignment(tex: string): boolean {
  if (/^[+-][A-Za-z]=[+-]?\d+(?:\.\d+)?$/.test(tex)) return true;
  const match = SIMPLE_DEF_HEAD_RE.exec(tex);
  if (!match) return false;
  const [, base, rhs] = match;
  if (
    /\\(?:pm|mp|text|ldots|cdots|dots|int|oint|lim|Rightarrow|iff)|[\u4e00-\u9fff]/.test(
      rhs,
    ) ||
    RELATION_TOKEN_RE.test(rhs)
  )
    return false;
  const knownFuncs = new Set([
    "sin",
    "cos",
    "tan",
    "cot",
    "sec",
    "csc",
    "ln",
    "log",
    "lg",
    "exp",
    "sqrt",
    "abs",
    "gcd",
    "lcm",
    "max",
    "min",
  ]);
  if (knownFuncs.has(base)) return false;
  if (base.startsWith("\\")) return !rhs.includes(base);
  const rhsRe = new RegExp(`(?<![\\\\A-Za-z])${base}(?![A-Za-z0-9_])`);
  return !rhsRe.test(rhs);
}
