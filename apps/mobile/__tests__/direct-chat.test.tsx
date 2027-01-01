import { Alert } from 'react-native';
import * as materials from '../src/services/studyDocument';
import { indexPages } from '../src/services/documentSearch';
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
import type { ReactNode } from 'react';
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
jest.mock('react-native-gesture-handler', () => ({
  GestureDetector: ({ children }: { children: ReactNode }) => children,
  GestureHandlerRootView: ({ children }: { children: ReactNode }) => children,
  usePanGesture: jest.fn(),
}));
jest.mock('../src/services/directModel', () => ({
  ...jest.requireActual('../src/services/directModel'),
  askModel: jest.fn(),
}));

jest.setTimeout(20_000);

function renderApp(openServer?: () => void) {
  return render(
    <SafeAreaProvider
      initialMetrics={{
        frame: { x: 0, y: 0, width: 400, height: 800 },
        insets: { top: 0, right: 0, bottom: 0, left: 0 },
      }}
    >
      <DirectChat openServer={openServer} />
    </SafeAreaProvider>,
  );
}

beforeEach(async () => {
  jest.clearAllMocks();
  await AsyncStorage.clear();
});

test('configures a direct model and restores local history after relaunch', async () => {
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
  fireEvent.press(screen.getByRole('button', { name: '历史会话' }));
  fireEvent.press(screen.getByRole('button', { name: '新建' }));
  provider.mockImplementationOnce(async (_config, _messages, _signal, onText) =>
    onText('第二个回答'),
  );
  fireEvent.changeText(screen.getByLabelText('消息'), '第二条消息');
  fireEvent.press(screen.getByRole('button', { name: '发送' }));
  expect(await screen.findByText('第二个回答')).toBeTruthy();
  await waitFor(() =>
    expect(screen.getByRole('button', { name: '发送' })).toBeOnTheScreen(),
  );
  fireEvent.press(screen.getByRole('button', { name: '历史会话' }));
  fireEvent.press(await screen.findByRole('button', { name: '第一条消息' }));
  expect(await screen.findByText('本机回复')).toBeTruthy();
  expect(screen.queryByText('第二个回答')).toBeNull();
  expect(provider.mock.calls[1][1]).toEqual([
    { role: 'user', content: '第二条消息' },
  ]);
  expect(provider).toHaveBeenCalledTimes(2);
});

test('the local drawer searches, pins, renames and deletes without a model request', async () => {
  jest.mocked(SecureStore.getItemAsync).mockResolvedValue(
    JSON.stringify({
      endpoint: 'https://model.example/v1/chat/completions',
      model: 'example-model',
      key: 'test-secret',
    }),
  );
  await AsyncStorage.setItem(
    'deeptutor:direct-history:v1',
    JSON.stringify([
      {
        id: '1',
        messages: [
          {
            id: 'm1',
            question: '代数课程',
            answer: '代数内容',
            failed: null,
            retryable: false,
          },
        ],
      },
      {
        id: '2',
        messages: [
          {
            id: 'm2',
            question: '几何课程',
            answer: '几何内容',
            failed: null,
            retryable: false,
          },
        ],
      },
    ]),
  );
  const app = renderApp();
  await act(async () => {});
  fireEvent.press(screen.getByRole('button', { name: '历史会话' }));
  fireEvent.press(screen.getByLabelText('搜索'));
  const search = screen.getByLabelText('搜索历史会话');
  fireEvent.changeText(search, '几何');
  expect(screen.queryByLabelText('代数课程')).toBeNull();
  const geometry = () => screen.getByRole('button', { name: '几何课程' });
  fireEvent(geometry(), 'longPress');
  fireEvent.press(screen.getByRole('button', { name: '置顶' }));
  expect(await screen.findByText('已置顶')).toBeTruthy();
  fireEvent(geometry(), 'longPress');
  fireEvent.press(screen.getByRole('button', { name: '重命名' }));
  fireEvent.changeText(screen.getByLabelText('标题'), '三角形');
  await act(async () => {
    fireEvent.press(screen.getByRole('button', { name: '保存' }));
  });
  fireEvent.changeText(screen.getByLabelText('搜索历史会话'), '');
  expect(screen.getByRole('button', { name: '三角形' })).toBeTruthy();
  app.unmount();

  renderApp();
  await act(async () => {});
  fireEvent.press(screen.getByRole('button', { name: '历史会话' }));
  expect(screen.getByText('已置顶')).toBeTruthy();
  fireEvent(screen.getByRole('button', { name: '三角形' }), 'longPress');
  fireEvent.press(screen.getByRole('button', { name: '删除' }));
  await act(async () => {
    fireEvent.press(screen.getByRole('button', { name: '确认删除' }));
  });
  expect(screen.queryByRole('button', { name: '三角形' })).toBeNull();
  fireEvent.press(screen.getByRole('button', { name: '收起历史会话' }));
  expect(screen.getByText('代数内容')).toBeTruthy();
  expect(askModel).not.toHaveBeenCalled();
});

test('left pan gesture dismisses the local history drawer', async () => {
  const { usePanGesture } = jest.requireMock(
    'react-native-gesture-handler',
  ) as {
    usePanGesture: jest.Mock;
  };
  jest.mocked(SecureStore.getItemAsync).mockResolvedValue(
    JSON.stringify({
      endpoint: 'https://model.example/v1/chat/completions',
      model: 'example-model',
      key: 'test-secret',
    }),
  );
  renderApp();
  await act(async () => {});
  fireEvent.press(screen.getByRole('button', { name: '历史会话' }));
  expect(screen.getByText('暂无历史会话')).toBeTruthy();
  const config = usePanGesture.mock.calls.at(-1)?.[0];
  act(() => {
    config.onDeactivate({ translationX: -60 });
  });
  expect(screen.queryByText('暂无历史会话')).toBeNull();
});

test('first-run API setup does not wait on the parental PIN', async () => {
  const read = jest.mocked(SecureStore.getItemAsync);
  read.mockImplementation(key =>
    String(key).includes('parent-pin')
      ? new Promise(() => {})
      : Promise.resolve(null),
  );
  renderApp(() => {});
  expect(
    await screen.findByRole('button', { name: 'DeepTutor · Server address' }),
  ).toBeTruthy();
  expect(screen.getByLabelText('API 地址')).toBeTruthy();
  expect(screen.queryByText('正在读取设置…')).toBeNull();
  expect(
    read.mock.calls.some(([key]) => String(key).includes('parent-pin')),
  ).toBe(false);
});

test('a configured user can switch to the server without opening the protected provider form', async () => {
  jest.mocked(SecureStore.getItemAsync).mockImplementation(async id =>
    id.includes('parent-pin')
      ? '123456'
      : JSON.stringify({ endpoint: 'https://example.test/v1', model: 'test', key: 'secret' }),
  );
  const openServer = jest.fn();
  renderApp(openServer);
  fireEvent.press(await screen.findByLabelText('模型设置'));
  fireEvent.press(await screen.findByText('DeepTutor · Server address'));
  expect(openServer).toHaveBeenCalledTimes(1);
  expect(screen.queryByLabelText('API Key')).toBeNull();
});

test.each(['read failure', 'malformed JSON', 'invalid configuration'])(
  'protects saved configuration on %s and retries without overwriting it',
  async failure => {
    const read = jest.mocked(SecureStore.getItemAsync);
    read.mockImplementation(async id =>
      id.includes('parent-pin')
        ? '123456'
        : JSON.stringify({ endpoint: 'https://example.test/v1', model: 'test', key: 'secret' }),
    );
    if (failure === 'read failure') read.mockRejectedValueOnce(new Error('locked'));
    else read.mockResolvedValueOnce(failure === 'malformed JSON' ? '{' : '{}');
    renderApp();
    const retry = await screen.findByText('重试');
    expect(screen.queryByLabelText('API 地址')).toBeNull();
    expect(SecureStore.setItemAsync).not.toHaveBeenCalled();
    fireEvent.press(retry);
    fireEvent.press(await screen.findByLabelText('模型设置'));
    fireEvent.press(await screen.findByText('API 配置'));
    expect(await screen.findByText('请输入家长密码以访问 API 配置。')).toBeTruthy();
    expect(screen.queryByLabelText('API Key')).toBeNull();
  },
);

test('an unreadable history is never replaced with an empty thread list', async () => {
  await AsyncStorage.setItem('deeptutor:direct-history:v1', '{');
  jest.mocked(SecureStore.getItemAsync).mockResolvedValue(null);
  renderApp();
  expect(await screen.findByText('重试')).toBeTruthy();
  expect(screen.queryByLabelText('API 地址')).toBeNull();
  expect(await AsyncStorage.getItem('deeptutor:direct-history:v1')).toBe('{');
});

test('parents can protect configuration without blocking ordinary chat', async () => {
  const config = JSON.stringify({
    endpoint: 'https://model.example/v1/chat/completions',
    model: 'example-model',
    key: 'test-secret',
  });
  let stored: string | null = null;
  jest
    .mocked(SecureStore.getItemAsync)
    .mockImplementation(async key =>
      key.includes('parent-pin') ? stored : config,
    );
  jest.mocked(SecureStore.setItemAsync).mockImplementation(async (_, value) => {
    stored = value;
  });
  jest.mocked(SecureStore.deleteItemAsync).mockImplementation(async () => {
    stored = null;
  });
  const press = async (label: string) => {
    await act(async () => {
      fireEvent.press(screen.getByText(label));
    });
  };
  const enter = (label: string, value: string) =>
    fireEvent.changeText(screen.getByLabelText(label), value);
  const settings = async () => {
    await act(async () => {
      fireEvent.press(screen.getByLabelText('模型设置'));
    });
  };
  renderApp();
  await act(async () => {});
  await settings();
  await press('家长控制');
  enter('设置 6 位数字密码', '123456');
  enter('确认密码', '123455');
  await press('开启保护');
  expect(stored).toBeNull();
  enter('确认密码', '123456');
  await press('开启保护');
  expect(stored).toBe('123456');
  await press('返回');
  await settings();
  await press('API 配置');
  enter('家长密码', '222222');
  await press('解锁配置');
  expect(screen.queryByLabelText('API 地址')).toBeNull();
  enter('家长密码', '123456');
  await press('解锁配置');
  expect(screen.getByLabelText('API 地址')).toBeTruthy();
  await press('返回');
  await settings();
  await press('家长控制');
  enter('家长密码', '123456');
  await press('关闭保护');
  expect(stored).toBeNull();
  expect(askModel).not.toHaveBeenCalled();
});

test('library keeps legacy files, searches, switches views and restores recycled entries', async () => {
  jest.mocked(SecureStore.getItemAsync).mockResolvedValue(
    JSON.stringify({
      endpoint: 'https://model.example/v1/chat/completions',
      model: 'example-model',
      key: 'test-secret',
    }),
  );
  const key = 'deeptutor.local-study.v1';
  const folders = [{ id: 'old', name: '考试', files: ['示例文档.pdf'] }];
  await AsyncStorage.setItem(key, JSON.stringify({ folders, paths: [] }));
  renderApp();
  await act(async () => {});
  const press = async (label: string) => {
    await act(async () => {
      fireEvent.press(screen.getByLabelText(label));
    });
  };
  const choose = async (label: string) => {
    await act(async () => {
      fireEvent.press(screen.getByText(label));
    });
  };
  await press('历史会话');
  await press('知识库管理');
  fireEvent.changeText(screen.getByLabelText('搜索资料'), '示例文档');
  expect(screen.getByLabelText('示例文档.pdf')).toBeTruthy();
  await press('更多操作');
  await choose('以列表形式查看');
  await press('更多操作');
  await choose('选择');
  await press('示例文档.pdf');
  await choose('移入回收站');
  expect(screen.queryByLabelText('示例文档.pdf')).toBeNull();
  await press('更多操作');
  await choose('回收站');
  await press('示例文档.pdf');
  await choose('恢复所选项目');
  await press('返回');
  await press('考试');
  expect(screen.getByLabelText('示例文档.pdf')).toBeTruthy();
  expect(JSON.parse((await AsyncStorage.getItem(key))!)).toMatchObject({
    folders,
    listMode: true,
    trash: [],
  });
  expect(askModel).not.toHaveBeenCalled();
});

test('mastery paths persist locally, mark recent selection and launch guided chat', async () => {
  jest.mocked(SecureStore.getItemAsync).mockResolvedValue(
    JSON.stringify({
      endpoint: 'https://model.example/v1/chat/completions',
      model: 'example-model',
      key: 'test-secret',
    }),
  );
  renderApp();
  await act(async () => {});
  const openDrawerPage = async (page: string) => {
    fireEvent.press(screen.getByLabelText('历史会话'));
    await act(async () => {
      fireEvent.press(screen.getByText(page));
    });
  };
  await openDrawerPage('精通之路');
  fireEvent.press(screen.getByLabelText('新建学习路径'));
  fireEvent.changeText(screen.getByLabelText('名称'), '等差数列');
  await act(async () => {
    fireEvent.press(screen.getByText('创建'));
  });
  expect(screen.getByText('等差数列')).toBeTruthy();
  await act(async () => {
    fireEvent.press(screen.getByText('等差数列'));
  });
  expect(screen.getByLabelText('消息').props.value).toBe(
    '请带我学习「等差数列」，从基础概念开始，结合例子讲解。',
  );
  await openDrawerPage('精通之路');
  expect(screen.getByText('上次选择')).toBeTruthy();
  expect(askModel).not.toHaveBeenCalled();
});

test('structured practice handles single, multi and blank questions with durable resume and path ratings', async () => {
  jest.mocked(SecureStore.getItemAsync).mockResolvedValue(
    JSON.stringify({
      endpoint: 'https://model.example/v1/chat/completions',
      model: 'example-model',
      key: 'test-secret',
    }),
  );
  renderApp();
  await act(async () => {});
  const open = async (page: string) => {
    fireEvent.press(screen.getByLabelText('历史会话'));
    await act(async () => {
      fireEvent.press(screen.getByText(page));
    });
  };
  await open('精通之路');
  fireEvent.press(screen.getByLabelText('新建学习路径'));
  fireEvent.changeText(screen.getByLabelText('名称'), '等差数列');
  await act(async () => {
    fireEvent.press(screen.getByText('创建'));
  });
  expect(screen.getByLabelText('未测评')).toBeTruthy();
  await act(async () => {
    fireEvent.press(screen.getByText('练习'));
  });
  const questions = [
    {
      type: 'single',
      stem: '若 2x + 3 = 11，求 x 的值。',
      options: ['2', '3', '4', '5'],
      answer: ['C'],
      explanation: '两边同时减去 3，再除以 2，得到 x = 4。',
    },
    {
      type: 'multi',
      stem: '下列哪些数满足 x² = 9？',
      options: ['3', '−3', '9', '0'],
      answer: ['A', 'B'],
      explanation: '3 和 −3 的平方都是 9。',
    },
    {
      type: 'blank',
      stem: '已知 3x = 18，则 x = ____。',
      options: [],
      answer: ['6'],
      explanation: '等式两边同时除以 3，得到 x = 6。',
    },
  ];
  jest
    .mocked(askModel)
    .mockImplementationOnce(async (_config, _messages, _signal, onText) =>
      onText(JSON.stringify(questions)),
    );
  const press = async (label: string) => {
    await act(async () => {
      fireEvent.press(screen.getByText(label));
    });
  };
  const tap = async (label: string) => {
    await act(async () => {
      fireEvent.press(screen.getByLabelText(label));
    });
  };
  expect(screen.getByLabelText('题目数量').props.value).toBe('10');
  fireEvent.changeText(screen.getByLabelText('题目数量'), '3');
  await press('等差数列');
  expect(screen.queryByText(questions[0].explanation)).toBeNull();
  await tap('C 4');
  await tap('返回');
  await press('等差数列');
  expect(screen.getByText('2/3')).toBeTruthy();
  await tap('A 3');
  await tap('B −3');
  await press('下一题');
  fireEvent.changeText(screen.getByLabelText('填写答案'), '7');
  await press('完成练习');
  expect(screen.getByText('答案解析')).toBeTruthy();
  expect(screen.getByText(/本组答对 2/)).toBeTruthy();
  await tap('返回');
  expect(screen.getByLabelText('3 个香蕉')).toBeTruthy();
  expect(askModel).toHaveBeenCalledTimes(1);
  expect(await AsyncStorage.getItem('deeptutor:direct-history:v1')).toBeNull();
});

test('linked PDF flows from a path into chat and practice without leaking answers or sending local excerpts', async () => {
  const doc = { parent: 'root', name: '试题.pdf' };
  const path = { id: 't', name: '水果超市', files: [] };
  const text =
    '1. 水果超市每个西瓜卖多少元？\nA.10 B.20 C.30 D.40\n正确答案： C';
  jest.mocked(SecureStore.getItemAsync).mockResolvedValue(
    JSON.stringify({
      endpoint: 'https://model.example/v1',
      model: 'test',
      key: 'test-secret',
    }),
  );
  await AsyncStorage.setItem(
    materials.storageKey,
    JSON.stringify({
      paths: [path],
      folders: [],
      rootFiles: [doc.name],
    }),
  );
  const read = jest.spyOn(materials, 'readDocument').mockResolvedValue({
    doc,
    hash: 'sample',
    index: indexPages([text]),
  });
  const confirm = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_title, _body, buttons) => {
      buttons
        ?.find(b => b.text === '本机查看' || b.text?.startsWith('原卷单选'))
        ?.onPress?.();
    });
  try {
    renderApp();
    const tap = async (label: string) => {
      const node = await screen.findByLabelText(label);
      await act(async () => {
        fireEvent.press(node);
      });
    };
    const press = async (label: string) => {
      const node = await screen.findByText(label);
      await act(async () => {
        fireEvent.press(node);
      });
    };
    await tap('历史会话');
    await press('精通之路');
    await tap('关联资料 · 水果超市');
    await press(doc.name);
    await press(path.name);
    expect(screen.getByText('PDF · ' + doc.name)).toBeTruthy();
    await tap('发送');
    expect(await screen.findByText(/正确答案是 C/)).toBeTruthy();
    expect(
      await AsyncStorage.getItem('deeptutor:direct-history:v1'),
    ).not.toContain('每个西瓜');
    await tap('历史会话');
    await tap('新建');
    expect(screen.queryByText('PDF · ' + doc.name)).toBeNull();
    await tap('历史会话');
    await press('精通之路');
    await press('练习');
    await press(path.name);
    expect(screen.queryByText(/正确答案/)).toBeNull();
    expect(screen.queryByText(/查看原文/)).toBeNull();
    await tap('C 30');
    expect(await screen.findByText('答案解析')).toBeTruthy();
    expect(screen.getByText(/第 1 页 · 查看原文/)).toBeTruthy();
    expect(askModel).not.toHaveBeenCalled();
  } finally {
    read.mockRestore();
    confirm.mockRestore();
  }
});

test('AI plan is previewed before saving, survives reopening and launches a point-specific lesson', async () => {
  jest.mocked(SecureStore.getItemAsync).mockResolvedValue(JSON.stringify({
    endpoint: 'https://model.example/v1', model: 'test', key: 'test-secret',
  }));
  const confirm = jest.spyOn(Alert, 'alert').mockImplementation((_title, _body, buttons) => {
    buttons?.find(b => b.text === '确认生成')?.onPress?.();
  });
  const provider = jest.mocked(askModel);
  provider.mockImplementationOnce(async (_config, _messages, _signal, delta) => {
    delta(JSON.stringify({ name: '函数入门', lessons: [{ name: '基础', points: [{ name: '定义域', goal: '找出所有合法输入。' }] }] }));
  });
  try {
    const app = renderApp();
    const press = async (name: string) => {
      const node = await screen.findByText(name);
      await act(async () => { fireEvent.press(node); });
    };
    const paths = async () => {
      fireEvent.press(await screen.findByLabelText('历史会话'));
      await press('精通之路');
    };
    await paths();
    fireEvent.press(await screen.findByLabelText('新建学习路径'));
    fireEvent.changeText(screen.getByLabelText('名称'), '函数');
    await press('AI 生成学习路径');
    expect(await screen.findByText('定义域')).toBeTruthy();
    expect(await AsyncStorage.getItem(materials.storageKey)).toBeNull();
    await press('保存学习路径');
    expect(await AsyncStorage.getItem(materials.storageKey)).toContain('定义域');
    app.unmount();
    renderApp();
    await paths();
    await press('函数入门');
    await press('定义域');
    expect((await screen.findByLabelText('消息')).props.value).toContain('找出所有合法输入。请从');
    expect(provider).toHaveBeenCalledTimes(1);
  } finally {
    confirm.mockRestore();
  }
});
