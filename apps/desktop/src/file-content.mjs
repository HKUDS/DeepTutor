import path from 'node:path';

// Match the chat preview's 8 MiB ceiling for text files.
const MAX_TEXT_BYTES = 8 * 1024 * 1024;
const TEXT_MIME = new Set([
  'application/javascript', 'application/json', 'application/toml', 'application/xml',
  'application/x-yaml', 'application/yaml',
]);
const TEXT_EXTENSIONS = new Set([
  '.c', '.cc', '.conf', '.cpp', '.css', '.csv', '.go', '.h', '.ini', '.js', '.json', '.jsx',
  '.log', '.markdown', '.md', '.py', '.rs', '.sql', '.toml', '.ts', '.tsv', '.tsx', '.txt',
  '.xml', '.yaml', '.yml',
]);

export function mediaType(headers) {
  return (headers.get('content-type') || '').split(';', 1)[0].trim().toLowerCase();
}

function hasAmbiguousTypeScriptMime(mime, extension) {
  return mime === 'video/vnd.dlna.mpeg-tts' && extension === '.ts';
}

export function canCopyFileText(headers, filename) {
  const mime = mediaType(headers);
  const extension = path.extname(filename).toLowerCase();
  return Number(headers.get('content-length')) <= MAX_TEXT_BYTES && (
    mime.startsWith('text/') || TEXT_MIME.has(mime) ||
    (mime === 'application/vnd.ms-excel' && extension === '.csv') ||
    hasAmbiguousTypeScriptMime(mime, extension) ||
    ((!mime || mime === 'application/octet-stream') &&
      TEXT_EXTENSIONS.has(extension))
  );
}

/**
 * What the "open in browser" HEAD probe should do.
 *
 * A deployment that requires sign-in answers with 401 or a redirect to its login
 * page; both mean "send the browser to log in", not "the file cannot be opened".
 */
export function browserOpenAction(status) {
  if (status === 401) return 'login';
  if ([301, 302, 303, 307, 308].includes(status)) return 'login';
  if (status >= 200 && status < 300) return 'open';
  return 'error';
}

export function mayOpenInBrowser(headers, filename) {
  const mime = mediaType(headers);
  if (hasAmbiguousTypeScriptMime(mime, path.extname(filename).toLowerCase())) return false;
  const activeType = ['text/html', 'application/xhtml+xml', 'image/svg+xml'].includes(mime);
  if (activeType) {
    const sandbox = headers.get('content-security-policy')?.split(';')
      .map(directive => directive.trim().toLowerCase())
      .find(directive => /^sandbox(?:\s|$)/.test(directive));
    return Boolean(sandbox && !sandbox.split(/\s+/).includes('allow-same-origin'));
  }
  return mime.startsWith('text/') || mime.startsWith('image/') ||
    mime.startsWith('video/') || mime.startsWith('audio/') || mime === 'application/pdf';
}

export async function readFileText(response, filename) {
  if (!response.ok || !canCopyFileText(response.headers, filename) || !response.body) {
    await response.body?.cancel();
    throw new Error('File cannot be copied as text');
  }
  const reader = response.body.getReader();
  const chunks = [];
  let length = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      length += value.byteLength;
      if (length > MAX_TEXT_BYTES) throw new Error('File exceeds the text limit');
      chunks.push(value);
    }
  } catch (error) {
    await reader.cancel().catch(() => {});
    throw error;
  } finally {
    reader.releaseLock();
  }
  const bytes = Buffer.concat(chunks, length);
  const charset = /;\s*charset\s*=\s*"?([^";\s]+)/i.exec(response.headers.get('content-type') || '')?.[1];
  const encoding = bytes[0] === 0xff && bytes[1] === 0xfe ? 'utf-16le' :
    bytes[0] === 0xfe && bytes[1] === 0xff ? 'utf-16be' : charset || 'utf-8';
  return new TextDecoder(encoding, { fatal: true }).decode(bytes);
}
