import { newCommandId } from '@/contracts/parse/turn-command';
import {
  citation,
  MaterialError,
  materialHits,
  sectionPassages,
  readingText,
  type Loaded,
} from './studyDocument';
import {
  generate,
  parsePaper,
  type Question,
  type Paper,
  type Topic,
} from './localPractice';
import type { ModelConfig } from './directModel';

export function originalQuestions(
  data: Loaded,
  topic: Topic,
  previous: Paper[],
) {
  const prior = new Set(
    previous
      .filter(p => p.topic.id === topic.id)
      .flatMap(p => p.questions.map(q => q.stem)),
  );
  const preferred = new Set(materialHits(data, topic.name));
  const seen = new Set<string>();
  const rows: { question: Question; priority: number }[] = [];
  const scoped = sectionPassages(data, topic.name);
  for (const p of scoped.length ? scoped : data.index.passages) {
    const reading = readingText(data.index, p);
    if (
      p.section === '资料分析' &&
      (reading.length < 160 ||
        /如图|下图|饼形图|下表|如表/.test(reading) ||
        !/\d/.test(reading))
    )
      continue;
    if (!p.number || seen.has(p.number)) continue;
    // Only self-contained single-choice questions with an explicit, unique key.
    const parts = p.text.match(
      /^\d+\s*[.、]\s*([\s\S]+?)\s+A[.、]\s*([\s\S]+?)\s+B[.、]\s*([\s\S]+?)\s+C[.、]\s*([\s\S]+?)\s+D[.、]\s*([\s\S]+?)\s+正确答案\s*:\s*([A-D])\s*$/,
    );
    if (
      !parts ||
      /如图|下图|上图|图形|所给图|下表|上表|见图|见表|�/.test(p.text)
    )
      continue;
    const stem = parts[1].trim(),
      options = parts.slice(2, 6).map(x => x.trim());
    if (
      (!reading &&
        /上述资料|根据材料|上述材料|根据资料|根据所给|下列材料/.test(p.text)) ||
      stem.length < 6 ||
      /正确答案/.test(stem) ||
      options.some(
        x => !x || /正确答案|\n\d+[.、]|(?:^|\s)[A-F][.、]/.test(x),
      ) ||
      new Set(options).size !== 4
    )
      continue;
    seen.add(p.number);
    rows.push({
      priority: (prior.has(stem) ? 2 : 0) + (preferred.has(p) ? 0 : 1),
      question: {
        type: 'single',
        reading: reading || undefined,
        stem,
        options,
        answer: [parts[6]],
        explanation:
          '原卷第 ' + p.number + ' 题标注的答案为 ' + parts[6] + '。',
        reference: citation(data, p),
      },
    });
  }
  return rows.sort((a, b) => a.priority - b.priority).map(row => row.question);
}

export async function materialPaper(
  config: ModelConfig,
  topic: Topic,
  count: number,
  previous: Paper[],
  signal: AbortSignal,
  data: Loaded,
  mode: 'original' | 'ai',
) {
  if (mode === 'original') {
    const pool = originalQuestions(data, topic, previous);
    if (pool.length < count)
      throw new MaterialError(
        '可用的原卷单选题有 ' + pool.length + ' 道，请减少题量或选择 AI 出题。',
      );
    const questions = pool.slice(0, count);
    parsePaper(JSON.stringify(questions), count);
    return {
      id: newCommandId(),
      topic,
      questions,
      responses: [],
      finished: null,
    } as Paper;
  }
  const hits = materialHits(data, topic.name, [], true);
  if (!hits.length)
    throw new MaterialError('没有找到适合出题的片段，请更换资料或路径。');
  return generate(
    config,
    topic,
    count,
    previous,
    signal,
    hits.map(p => ({ text: p.text, reference: citation(data, p) })),
  );
}
