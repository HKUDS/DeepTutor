import { indexPages, type DocumentIndex } from './documentSearch';

type Pdf = {
  extract(uri: string): Promise<string[]>;
  readIndex?(uri: string): Promise<{ hash: string; data?: string }>;
  writeIndex?(uri: string, hash: string, data: string): Promise<void>;
};

// Increment whenever tokenization, chunk boundaries or vector weighting change.
export const version = 2;

function encode(index: DocumentIndex) {
  return JSON.stringify({
    ...index,
    version,
    idf: Array.from(index.idf),
    vectors: index.vectors.map(v => Array.from(v)),
  });
}

function decode(raw: string): DocumentIndex | undefined {
  const data = JSON.parse(raw);
  if (
    data.version !== version ||
    !Number.isInteger(data.pages) ||
    !Array.isArray(data.passages) ||
    !data.passages.length ||
    !Array.isArray(data.idf) ||
    data.passages.length !== data.vectors.length
  )
    return;
  return {
    pages: data.pages,
    passages: data.passages,
    idf: new Map(data.idf),
    vectors: data.vectors.map(
      (entries: [string, number][]) => new Map(entries),
    ),
  };
}

export async function loadDocumentIndex(
  pdf: Pdf,
  uri: string,
  active: () => boolean,
  onBuild: () => void,
) {
  let hash: string | undefined;
  try {
    const stored = await pdf.readIndex?.(uri);
    hash = stored?.hash;
    if (stored?.data) {
      const index = decode(stored.data);
      if (index) return { index, hash, status: '已复用索引' };
    }
  } catch {
    // Old or unreadable cache entries can be rebuilt from the source PDF.
  }
  if (!active()) return;
  onBuild();
  const pages = await pdf.extract(uri);
  if (!active()) return;
  const index = indexPages(pages);
  if (index.passages.length && hash && pdf.writeIndex) {
    try {
      await pdf.writeIndex(uri, hash, encode(index));
      return { index, hash, status: '索引已保存' };
    } catch {
      // Storage pressure should not prevent reading this document.
    }
  }
  return { index, hash, status: '临时索引' };
}
