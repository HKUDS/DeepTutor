import AsyncStorage from '@react-native-async-storage/async-storage';
import * as SecureStore from 'expo-secure-store';
import { useEffect, useRef, useState } from 'react';
import { newCommandId } from '@/contracts/parse/turn-command';
import { Action, ErrorNotice, Field } from '../components/FormControls';
import { FormScreen, LoadingScreen } from '../components/Screen';
import type { ChatExchange } from '../features/sessions/history';
import {
  askModel,
  modelEndpoint,
  type ModelConfig,
} from '../services/directModel';
import { DirectChatScreen } from './DirectChatScreen';

const CONFIG = 'deeptutor.direct-model.v1';
const HISTORY = 'deeptutor:direct-history:v1';
type Thread = {
  id: string;
  messages: ChatExchange[];
  title?: string;
  pinned?: boolean;
  createdAt?: number;
  updatedAt?: number;
};
type Panel = 'chat' | 'settings';

export function DirectChat({ openServer }: { openServer?: () => void }) {
  const [panel, setPanel] = useState<Panel>('chat');
  const [loading, setLoading] = useState(true);
  const [config, setConfig] = useState<ModelConfig | null>(null);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [chatEpoch, setChatEpoch] = useState(0);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const saving = useRef(false);
  const [endpoint, setEndpoint] = useState('');
  const [model, setModel] = useState('');
  const [key, setKey] = useState('');

  useEffect(() => {
    let mounted = true;
    Promise.allSettled([
      SecureStore.getItemAsync(CONFIG),
      AsyncStorage.getItem(HISTORY),
    ]).then(([settings, history]) => {
      if (!mounted) return;
      try {
        if (settings.status === 'fulfilled' && settings.value) {
          const value: ModelConfig = JSON.parse(settings.value);
          setConfig(value);
          setEndpoint(value.endpoint);
          setModel(value.model);
          setKey(value.key);
        } else {
          setPanel('settings');
        }
        if (history.status === 'fulfilled' && history.value) {
          const saved: Thread[] = JSON.parse(history.value);
          setThreads(saved);
          setSelected(saved[0]?.id ?? null);
        } else if (history.status === 'rejected') {
          setError('无法读取手机上的会话历史。');
        }
      } catch {
        setError('无法读取本机保存的数据。');
      } finally {
        setLoading(false);
      }
    });
    return () => {
      mounted = false;
      request.current?.abort();
    };
  }, []);

  const current = threads.find(thread => thread.id === selected);
  const messages = current?.messages ?? [];

  async function saveConfig() {
    if (saving.current) return;
    saving.current = true;
    try {
      const value = {
        endpoint: modelEndpoint(endpoint),
        model: model.trim(),
        key: key.trim(),
      };
      if (!value.model || !value.key)
        throw new Error('请输入模型名称和 API Key。');
      await SecureStore.setItemAsync(CONFIG, JSON.stringify(value));
      setConfig(value);
      setError(null);
      setPanel('chat');
    } catch {
      setError(
        '无法保存。请检查 HTTPS 地址、模型名称和 API Key，以及设备安全存储是否可用。',
      );
    } finally {
      saving.current = false;
    }
  }

  function send(text: string) {
    if (!config || request.current || !text.trim()) return false;
    const controller = new AbortController();
    request.current = controller;
    const threadId = current?.id ?? newCommandId();
    const exchange: ChatExchange = {
      id: newCommandId(),
      question: text.trim(),
      answer: '',
      failed: '回复未完成。',
      retryable: false,
    };
    let answer = '';
    let failure: string | null = exchange.failed;
    const now = Math.floor(Date.now() / 1000);
    const snapshot = (draft: ChatExchange): Thread[] => [
      {
        ...current,
        id: threadId,
        createdAt: current ? current.createdAt : now,
        updatedAt: now,
        messages: [...messages, draft],
      },
      ...threads.filter(thread => thread.id !== threadId),
    ];
    setSelected(threadId);
    setError(null);
    setRunning(true);
    setThreads(snapshot({ ...exchange, failed: null }));
    const deadline = setTimeout(() => controller.abort(), 120_000);
    async function run(activeConfig: ModelConfig) {
      try {
        await AsyncStorage.setItem(HISTORY, JSON.stringify(snapshot(exchange)));
        await askModel(
          activeConfig,
          [
            ...messages
              .filter(item => item.answer && !item.failed)
              .flatMap(item => [
                { role: 'user' as const, content: item.question },
                { role: 'assistant' as const, content: item.answer },
              ]),
            { role: 'user', content: exchange.question },
          ],
          controller.signal,
          delta => {
            answer += delta;
            setThreads(snapshot({ ...exchange, answer, failed: null }));
          },
        );
        failure = null;
      } catch {
        setError('回复未完成。请检查模型地址、凭据和网络，或重新发送问题。');
      } finally {
        clearTimeout(deadline);
        const saved = snapshot({ ...exchange, answer, failed: failure });
        setThreads(saved);
        try {
          await AsyncStorage.setItem(HISTORY, JSON.stringify(saved));
        } catch {
          setError('本次会话未能保存到手机。');
        } finally {
          request.current = null;
          setRunning(false);
        }
      }
    }
    run(config).catch(() => {});
    return true;
  }

  if (loading) return <LoadingScreen label="正在读取本机数据…" />;
  if (!config || panel === 'settings')
    return (
      <FormScreen
        title="API 配置"
        description="连接 OpenAI 兼容的模型 API。会话保存在本机。"
      >
        {!config && openServer ? (
          <Action
            title="DeepTutor · Server address"
            tone="secondary"
            onPress={openServer}
          />
        ) : null}
        <Field
          label="API 地址"
          value={endpoint}
          onChangeText={setEndpoint}
          autoCapitalize="none"
          keyboardType="url"
          placeholder="https://api.example.com/v1"
        />
        <Field
          label="模型名称"
          value={model}
          onChangeText={setModel}
          autoCapitalize="none"
        />
        <Field
          label="API Key"
          value={key}
          onChangeText={setKey}
          autoCapitalize="none"
          secureTextEntry
          autoCorrect={false}
        />
        <ErrorNotice message={error} />
        <Action
          title="保存并开始聊天"
          onPress={() => {
            saveConfig().catch(() => {});
          }}
        />
        {config ? (
          <Action
            title="返回"
            tone="secondary"
            onPress={() => setPanel('chat')}
          />
        ) : null}
      </FormScreen>
    );
  function openChat(id: string | null) {
    setSelected(id);
    if (id !== selected || id === null) {
      setChatEpoch(value => value + 1);
      setError(null);
    }
    setPanel('chat');
  }

  return (
    <>
      <DirectChatScreen
        key={chatEpoch}
        initialDraft={''}
        title={current ? titleOf(current) : config.model}
        messages={messages}
        running={running}
        error={error}
        onSend={send}
        onStop={() => request.current?.abort()}
        onNewChat={() => openChat(null)}
        onOpenSettings={() => setPanel('settings')}
      />
    </>
  );
}

function titleOf(thread: Thread) {
  return (
    thread.title ??
    thread.messages[0]?.question.replace(/\s+/g, ' ').slice(0, 60) ??
    '未命名会话'
  );
}
