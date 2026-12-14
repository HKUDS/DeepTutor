import {
  indexPages,
  localAnswer,
  retrieve,
  groundedPrompt,
} from '../src/services/documentSearch';

const index = indexPages([
  '封面',
  '1. 某书店购进书本\nA.10 B.20\n正确答案： B\n你的答案： A\n· 本试卷由粉笔用户隐私生成 第 2 页，共 3 页\n2. 一家水果商店购进苹果',
  '和葡萄，求总价\nA.30 B.40\n正确答案： A\n3. 未提供答案',
]);
test('题号精确检索并保留真实 PDF 页码', () => {
  expect(retrieve(index, '第１题的答案')).toEqual([
    expect.objectContaining({ number: '1', page: 2 }),
  ]);
  expect(localAnswer(retrieve(index, '1'))).toContain('B。[1]');
  expect(retrieve(index, '第11题')).toEqual([]);
});
test('词频向量检索与跨页引用', () => {
  const hits = retrieve(index, '水果商店');
  expect(hits.map(p => p.page)).toEqual([2, 3]);
  expect(localAnswer(hits)).toContain('A。[2]');
  expect(retrieve(index, '为什么？', hits)).toEqual(hits);
  expect(retrieve(index, '第1题', hits)[0].number).toBe('1');
});
test('模型上下文只包含命中内容并过滤个人答题和页脚信息', () => {
  const prompt = groundedPrompt('问题', retrieve(index, '1'));
  expect(prompt).toContain('书店');
  expect(prompt).not.toMatch(/你的答案|隐私|苹果/);
});
test('无文字、未知主题和无标准答案均不猜测答案', () => {
  expect(indexPages([' ', '']).passages).toEqual([]);
  expect(retrieve(index, '量子隧穿')).toEqual([]);
  expect(localAnswer(retrieve(index, '3'))).not.toContain('正确答案是');
});
test('不同资料独立查询，相同题号有冲突时不下结论', () => {
  const other = indexPages(['1. 甲\n正确答案： D\n1. 乙\n正确答案： A']);
  expect(localAnswer(retrieve(other, '1'))).not.toContain('正确答案是');
  expect(retrieve(index, '1')[0].text).not.toContain('甲');
});
