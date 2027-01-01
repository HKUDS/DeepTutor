import AsyncStorage from '@react-native-async-storage/async-storage';
import { File, Paths } from 'expo-file-system';
import { NativeModules } from 'react-native';
import { loadDocumentIndex, version } from './documentIndex';
import { retrieve, type DocumentIndex, type Passage } from './documentSearch';

export const storageKey = 'deeptutor.local-study.v1';
export type StudyDocument = { parent: string; name: string };
export type Citation = {
  doc: StudyDocument;
  hash: string;
  page: number;
  offset: number;
  version: number;
};
export type LibraryStore = {
  folders: { id: string; files: string[]; name: string }[];
  rootFiles?: string[];
  trash?: string[];
};
export type Loaded = { index: DocumentIndex; hash: string; doc: StudyDocument };
export class MaterialError extends Error {}

export function documents(store: LibraryStore) {
  const trash = new Set(store.trash);
  return [
    { id: 'root', files: store.rootFiles ?? [], name: '资料空间' },
    ...store.folders,
  ].flatMap(folder =>
    trash.has(folder.id)
      ? []
      : folder.files
          .filter(
            file =>
              /\.pdf$/i.test(file) &&
              !trash.has(folder.id + '/' + file) &&
              !/[\\/]/.test(file),
          )
          .map(name => ({
            doc: { parent: folder.id, name },
            folder: folder.name,
          })),
  );
}
export const sameDoc = (a?: StudyDocument, b?: StudyDocument) =>
  a?.parent === b?.parent && a?.name === b?.name;
export async function listDocuments() {
  const raw = await AsyncStorage.getItem(storageKey);
  return raw ? documents(JSON.parse(raw)) : [];
}

export async function readDocument(
  doc: StudyDocument,
  signal?: AbortSignal,
): Promise<Loaded> {
  if (!(await listDocuments()).some(item => sameDoc(item.doc, doc)))
    throw new MaterialError('资料已移除，请从回收站恢复或重新选择 PDF。');
  const pdf = NativeModules.LocalPdf;
  if (!pdf) throw new MaterialError('当前安装包不支持本机 PDF 解析。');
  const file = new File(Paths.document, 'study', doc.parent, doc.name);
  const result = await loadDocumentIndex(
    pdf,
    file.uri,
    () => !signal?.aborted,
    () => {},
  );
  if (!result?.hash || !result.index.passages.length)
    throw new MaterialError(
      '无法读取这份资料的文字，请检查文件或改选其他 PDF。',
    );
  return { doc, index: result.index, hash: result.hash };
}
export function citation(data: Loaded, p: Passage): Citation {
  return {
    doc: data.doc,
    hash: data.hash,
    page: p.page,
    version,
    offset: data.index.passages.indexOf(p),
  };
}
export function resolve(data: Loaded, ref: Citation) {
  const p = data.index.passages[ref.offset];
  return ref.version === version &&
    sameDoc(data.doc, ref.doc) &&
    data.hash === ref.hash &&
    p?.page === ref.page
    ? p
    : undefined;
}

export function sectionPassages(data: Loaded, topic: string) {
  return data.index.passages.filter(
    p => p.section && topic.includes(p.section),
  );
}

export function readingText(index: DocumentIndex, p: Passage) {
  return (p.reading ?? [])
    .map((i, j, offsets) => {
      const block = index.passages[i];
      const prev = index.passages[offsets[j - 1]];
      return prev?.page === block.page &&
        prev.text.endsWith(block.text.slice(0, 70))
        ? block.text.slice(70)
        : block.text;
    })
    .join('\n');
}

export function materialHits(
  data: Loaded,
  query: string,
  previous: Citation[] = [],
  overview = false,
) {
  const { index } = data;
  if (overview) {
    const scoped = sectionPassages(data, query);
    if (scoped.length) {
      const material = scoped.filter(
        p =>
          !p.number && p.text.length > 80 && !/如图|下图|饼形图/.test(p.text),
      );
      const samples = material.length ? material : scoped;
      return samples.slice(0, 4);
    }
  }
  const prior = previous.flatMap(ref => resolve(data, ref) ?? []);
  const hits = retrieve(index, query, prior);
  if (hits.length === 1 && hits[0].reading) {
    return [
      hits[0],
      ...hits[0].reading.slice(0, 3).map(i => index.passages[i]),
    ];
  }
  if (hits.length || !overview || /\d+\s*题/.test(query)) return hits;
  // For a general introduction, use clearly marked samples rather than a false keyword match.
  const long = index.passages.filter(p => p.text.length >= 65);
  const candidates = long.length ? long : index.passages;
  const count = Math.min(4, candidates.length);
  return Array.from(
    { length: count },
    (_, i) => candidates[Math.floor((i * candidates.length) / count)],
  );
}
export function validCitations(text: string, n: number) {
  return text.replace(/\[(\d+)\]/g, (tag, id) =>
    Number(id) > 0 && Number(id) <= n ? tag : '[未核实]',
  );
}
