import { loadDocumentIndex } from '../src/services/documentIndex';
import { retrieve, localAnswer } from '../src/services/documentSearch';

function fixture() {
  let data: string | undefined;
  const pdf = {
    readIndex: jest.fn(async () => ({ hash: 'hash', data })),
    writeIndex: jest.fn(async (_uri: string, _hash: string, value: string) => {
      data = value;
    }),
    extract: jest.fn(async () => ['1. 水果超市\n正确答案： C']),
  };
  const load = () =>
    loadDocumentIndex(pdf, 'file:///study/test.pdf', () => true, jest.fn());
  return { pdf, load };
}

test('重新进入直接恢复向量与页码，不二次解析', async () => {
  const { pdf, load } = fixture();
  const first = await load();
  const second = await load();
  expect(pdf.extract).toHaveBeenCalledTimes(1);
  expect(pdf.writeIndex).toHaveBeenCalledTimes(1);
  expect(second?.status).toBe('已复用索引');
  expect(second?.index).toEqual(first?.index);
  expect(localAnswer(retrieve(second!.index, '水果超市'))).toContain('C。[1]');
});

test.each(['{', '{"version":0}', undefined])(
  '损坏、过期或内容变更未命中时重建 %s',
  async data => {
    const { pdf, load } = fixture();
    await load();
    pdf.readIndex.mockResolvedValueOnce({ hash: 'changed', data });
    pdf.extract.mockResolvedValueOnce(['1. 新题\n正确答案： A']);
    expect(localAnswer(retrieve((await load())!.index, '1'))).toContain(
      'A。[1]',
    );
    expect(pdf.writeIndex).toHaveBeenLastCalledWith(
      expect.any(String),
      'changed',
      expect.any(String),
    );
  },
);

test('写盘失败仍能查询，退出后不写入过期结果', async () => {
  const { pdf, load } = fixture();
  pdf.writeIndex.mockRejectedValueOnce(new Error('disk'));
  expect((await load())?.status).toBe('临时索引');
  await loadDocumentIndex(pdf, 'file:///old', () => false, jest.fn());
  expect(pdf.extract).toHaveBeenCalledTimes(1);
  expect(pdf.writeIndex).toHaveBeenCalledTimes(1);
});
