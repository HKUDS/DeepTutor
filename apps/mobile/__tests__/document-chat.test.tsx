import { act, fireEvent, render, screen } from '@testing-library/react-native';
import { Alert, NativeModules } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { DocumentChat } from '../src/screens/DocumentChat';
import { askModel } from '../src/services/directModel';

jest.mock('../src/services/directModel', () => ({
  ...jest.requireActual('../src/services/directModel'),
  askModel: jest.fn(),
}));

afterEach(() => {
  jest.restoreAllMocks();
  delete NativeModules.LocalPdf;
});

test('本地查询不联网，用户确认后仅发送命中片段，流式展示引用', async () => {
  NativeModules.LocalPdf = {
    extract: jest
      .fn()
      .mockResolvedValue(['封面', '7. 测试题\n正确答案： C\n8. 不相关']),
  };
  const confirm = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  const model = jest
    .mocked(askModel)
    .mockImplementation(async (_config, _messages, _signal, onText) => {
      onText('推导结果');
      onText(' [1]');
    });
  render(
    <SafeAreaProvider
      initialMetrics={{
        frame: { x: 0, y: 0, width: 390, height: 800 },
        insets: { top: 0, right: 0, bottom: 0, left: 0 },
      }}
    >
      <DocumentChat
        config={{
          endpoint: 'https://model.example/v1',
          key: '',
          model: 'test',
        }}
        name="试卷.pdf"
        uri="file:///study/test.pdf"
        close={() => {}}
      />
    </SafeAreaProvider>,
  );
  fireEvent.press(await screen.findByText('第7题的正确答案是什么？'));
  expect(screen.getByText(/原卷给出的正确答案是 C/)).toBeTruthy();
  fireEvent.press(screen.getByText(/PDF 第 2 页/));
  expect(screen.getAllByText('试卷.pdf')).toHaveLength(2);
  fireEvent.press(screen.getByText(/AI 解读/));
  expect(model).not.toHaveBeenCalled();
  await act(async () => {
    confirm.mock.calls[0][2]?.[1].onPress?.();
  });
  expect(model).toHaveBeenCalledTimes(1);
  expect(model.mock.calls[0][1][0].content).not.toMatch(/不相关|封面/);
  expect(await screen.findByText(/推导结果/)).toBeTruthy();
});
