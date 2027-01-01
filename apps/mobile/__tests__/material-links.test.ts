import { indexPages } from '../src/services/documentSearch';
import {
  documents,
  citation,
  resolve,
  materialHits,
  validCitations,
} from '../src/services/studyDocument';
import {
  originalQuestions,
  materialPaper,
} from '../src/services/materialPractice';
import { submit, stats, parsePaper } from '../src/services/localPractice';
import { askModel } from '../src/services/directModel';
jest.mock('../src/services/directModel', () => ({ askModel: jest.fn() }));
jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
const doc = { parent: 'test', name: '资料.pdf' };
const topic = { id: 't', name: '水果超市', material: doc };
const data = {
  doc,
  hash: 'v1',
  index: indexPages([
    '1. 小明在图书馆看书几小时？\nA.1 B.2 C.3 D.4\n正确答案： A',
    '2. 某水果超市苹果多少钱？\nA.10 B.20 C.30 D.40\n正确答案： C\n3. 如图所示有几个点？\nA.1 B.2 C.3 D.4\n正确答案： B\n4. 这是一道没有答案的题\nA.a B.b C.c D.d',
  ]),
};
const config = { model: 'fake', endpoint: 'https://example.org', key: '' };
const signal = new AbortController().signal;
test('资料选择排除回收站及非 PDF', () => {
  expect(
    documents({
      folders: [{ id: 'f', name: '文件夹', files: ['a.pdf'] }],
      rootFiles: ['a.pdf', 'b.PDF', 'x.txt'],
      trash: ['f', 'root/a.pdf'],
    }).map(x => x.doc.name),
  ).toEqual(['b.PDF']);
});
test('引用按文件、内容指纹和页码核对，追问不借用其他资料', () => {
  const ref = citation(data, data.index.passages[1]);
  expect(resolve(data, ref)?.number).toBe('2');
  expect(resolve({ ...data, hash: 'changed' }, ref)).toBeUndefined();
  expect(resolve(data, { ...ref, page: 1 })).toBeUndefined();
  expect(materialHits(data, '为什么？', [ref])[0].number).toBe('2');
  expect(
    materialHits({ ...data, doc: { ...doc, parent: 'other' } }, '为什么？', [
      ref,
    ]),
  ).toEqual([]);
  expect(materialHits(data, '第99题', [], true)).toEqual([]);
  expect(validCitations('答案 [1] [5]', 1)).toBe('答案 [1] [未核实]');
});
test('原卷练习优先匹配主题，只收完整单选题，本机完成评分与引用', async () => {
  expect(originalQuestions(data, topic, [])).toHaveLength(2);
  const p = await materialPaper(config, topic, 1, [], signal, data, 'original');
  expect(p.questions[0].stem).toContain('水果超市');
  expect(p.questions[0].stem).not.toContain('正确答案');
  expect(p.questions[0].reference?.page).toBe(2);
  const done = submit(p, ['C']);
  expect(stats([done]).right).toBe(1);
  expect(originalQuestions(data, topic, [done])[0].stem).toContain('图书馆');
  await expect(
    materialPaper(config, topic, 3, [], signal, data, 'original'),
  ).rejects.toThrow('2 道');
  expect(askModel).not.toHaveBeenCalled();
});
test('AI 出题只发送选中的片段，来源必须指向有效片段', async () => {
  const q = {
    type: 'single',
    stem: '新题',
    options: ['a', 'b'],
    answer: ['B'],
    explanation: '解释',
    source: 1,
  };
  jest
    .mocked(askModel)
    .mockImplementationOnce(async (_c, messages, _s, onText) => {
      expect(messages[0].content).toContain('水果超市苹果');
      expect(messages[0].content).not.toMatch(/图书馆|资料\.pdf/);
      onText(JSON.stringify([q]));
    });
  const p = await materialPaper(config, topic, 1, [], signal, data, 'ai');
  expect(p.questions[0].reference?.page).toBe(2);
  for (const source of [0, 2, undefined, 1.2])
    expect(() =>
      parsePaper(JSON.stringify([{ ...q, source }]), 1, [
        citation(data, data.index.passages[1]),
      ]),
    ).toThrow('source');
});

test('跨页资料分析只取同章节阅读材料，排除依赖缺失图表的题', () => {
  const exam = {
    ...data,
    index: indexPages([
      '一. 常识判断：示例\n1. 这是一道常识判断题\nA.1 B.2 C.3 D.4\n正确答案： A\n二. 资料分析：阅读材料',
      '下图为产值统计，无法提取。\n2. 商品销售额是多少？\nA.1 B.2 C.3 D.4\n正确答案： C\n' +
        '企业投资100万元，同比增长20%。'.repeat(14),
      '第一季度投资额保持增长。\n3. 企业投资数额是多少万元？\nA.100 B.200 C.300 D.400\n正确答案： A',
    ]),
  };
  const subject = { ...topic, name: '行测资料分析' };
  const pool = originalQuestions(exam, subject, []);
  expect(pool).toHaveLength(1);
  expect(pool[0].reading).toContain('第一季度');
  expect(pool[0].reading).toContain('投资100万元');
  expect(pool[0].reading).not.toContain('正确答案');
  expect(materialHits(exam, subject.name, [], true).map(p => p.page)).toEqual([
    2,
  ]);
  expect(materialHits(exam, '第3题').map(p => p.page)).toEqual([3, 2, 3]);
  expect(resolve(exam, { ...pool[0].reference!, version: 0 })).toBeUndefined();
});
