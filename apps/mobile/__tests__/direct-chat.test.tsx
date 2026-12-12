import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import * as SecureStore from 'expo-secure-store';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { DirectChat } from '../src/screens/DirectChat';
import { askModel } from '../src/services/directModel';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(),
  setItemAsync: jest.fn(),
  deleteItemAsync: jest.fn(),
}));
jest.mock('../src/services/directModel', () => ({
  ...jest.requireActual('../src/services/directModel'),
  askModel: jest.fn(),
}));

jest.setTimeout(20_000);

function renderApp() {
  return render(
    <SafeAreaProvider
      initialMetrics={{
        frame: { x: 0, y: 0, width: 400, height: 800 },
        insets: { top: 0, right: 0, bottom: 0, left: 0 },
      }}
    >
      <DirectChat />
    </SafeAreaProvider>,
  );
}

beforeEach(async () => {
  jest.clearAllMocks();
  await AsyncStorage.clear();
});

test('configures a direct model, persists local history and starts a new chat', async () => {
  const settings = jest.mocked(SecureStore.getItemAsync);
  const saveSettings = jest.mocked(SecureStore.setItemAsync);
  const provider = jest.mocked(askModel);
  settings.mockResolvedValue(null);
  provider.mockImplementation(async (_config, _messages, _signal, onText) => {
    onText('## 本机');
    onText('回复');
  });
  const app = renderApp();
  await act(async () => {});
  fireEvent.changeText(
    screen.getByLabelText('API 地址'),
    'https://model.example/v1',
  );
  fireEvent.changeText(screen.getByLabelText('模型名称'), 'example-model');
  fireEvent.changeText(screen.getByLabelText('API Key'), 'test-secret');
  fireEvent.press(screen.getByRole('button', { name: '保存并开始聊天' }));
  fireEvent.changeText(await screen.findByLabelText('消息'), '第一条消息');
  fireEvent.press(screen.getByRole('button', { name: '发送' }));
  expect(await screen.findByText('本机回复')).toBeTruthy();
  await waitFor(async () => {
    expect(await AsyncStorage.getItem('deeptutor:direct-history:v1')).toContain(
      '## 本机回复',
    );
  });
  expect(
    await AsyncStorage.getItem('deeptutor:direct-history:v1'),
  ).not.toContain('test-secret');
  expect(provider).toHaveBeenCalledWith(
    {
      endpoint: 'https://model.example/v1/chat/completions',
      model: 'example-model',
      key: 'test-secret',
    },
    [{ role: 'user', content: '第一条消息' }],
    expect.anything(),
    expect.any(Function),
  );
  app.unmount();
  settings.mockResolvedValue(saveSettings.mock.calls[0][1]);
  renderApp();
  expect(await screen.findByText('本机回复')).toBeTruthy();
  expect(provider).toHaveBeenCalledTimes(1);
  fireEvent.press(screen.getByRole('button', { name: '新建对话' }));
  provider.mockImplementationOnce(async (_config, _messages, _signal, onText) =>
    onText('第二个回答'),
  );
  fireEvent.changeText(screen.getByLabelText('消息'), '第二条消息');
  fireEvent.press(screen.getByRole('button', { name: '发送' }));
  expect(await screen.findByText('第二个回答')).toBeTruthy();
  expect(screen.queryByText('本机回复')).toBeNull();
  expect(provider.mock.calls[1][1]).toEqual([
    { role: 'user', content: '第二条消息' },
  ]);
  expect(provider).toHaveBeenCalledTimes(2);
});
