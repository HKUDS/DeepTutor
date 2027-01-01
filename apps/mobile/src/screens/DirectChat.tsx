import { Alert } from 'react-native';
import {
  readDocument,
  resolve,
  citation,
  materialHits,
  MaterialError,
  validCitations,
  type StudyDocument,
  type Citation,
} from '../services/studyDocument';
import { groundedPrompt, localAnswer } from '../services/documentSearch';
import { LocalSettings } from './LocalSettings';
import { StudyHub, type StudyPage } from './StudyHub';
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
import { LocalHistoryDrawer } from './LocalHistoryDrawer';

const CONFIG = 'deeptutor.direct-model.v1';
const HISTORY = 'deeptutor:direct-history:v1';
type Thread = {
  id: string;
  material?: StudyDocument;
  messages: (ChatExchange & { references?: Citation[] })[];
  title?: string;
  pinned?: boolean;
  createdAt?: number;
  updatedAt?: number;
};
type Panel = StudyPage | 'chat' | 'history' | 'settings';

export function DirectChat({ openServer }: { openServer?: () => void }) {
  const [prompt, setPrompt] = useState('');
  const [material, bind] = useState<StudyDocument>();
  const [pointRef, setPointRef] = useState<Citation>();
  const [subject, setSubject] = useState('');
  const [checking, check] = useState(false);
  const [panel, setPanel] = useState<Panel>('chat');
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [config, setConfig] = useState<ModelConfig | null>(null);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [chatEpoch, setChatEpoch] = useState(0);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const saving = useRef(false);
  const editingHistory = useRef(false);
  const [endpoint, setEndpoint] = useState('');
  const [model, setModel] = useState('');
  const [key, setKey] = useState('');

  useEffect(() => {
    let mounted = true;
    // A storage failure must never expose setup or replace an unread history.
    Promise.all([
      SecureStore.getItemAsync(CONFIG),
      AsyncStorage.getItem(HISTORY),
    ])
      .then(([settings, history]) => {
        if (!mounted) return;
        const saved: Thread[] = history === null ? [] : JSON.parse(history);
        if (!Array.isArray(saved) || !saved.every(
          thread => typeof thread?.id === 'string' && Array.isArray(thread.messages),
        )) throw new Error('Invalid history');
        if (settings === null) {
          setPanel('settings');
        } else {
          const value: ModelConfig = JSON.parse(settings);
          if (!value?.model?.trim() || !value.key?.trim())
            throw new Error('Invalid model configuration');
          modelEndpoint(value.endpoint);
          setConfig(value);
          setEndpoint(value.endpoint);
          setModel(value.model);
          setKey(value.key);
        }
        setThreads(saved);
        bind(saved[0]?.material);
        setSelected(saved[0]?.id ?? null);
      })
      .catch(() => {
        if (mounted) setLoadFailed(true);
      })
      .finally(() => {
        if (mounted) setLoading(false);
      });
    return () => {
      mounted = false;
      request.current?.abort();
    };
  }, [attempt]);

  const current = threads.find(thread => thread.id === selected);
  const messages = current?.messages ?? [];

  async function editHistory(update: (threads: Thread[]) => Thread[]) {
    if (request.current || editingHistory.current)
      throw new Error('会话正在保存。');
    editingHistory.current = true;
    try {
      const next = update(threads);
      await AsyncStorage.setItem(HISTORY, JSON.stringify(next));
      setThreads(next);
      if (!next.some(thread => thread.id === selected)) {
        setSelected(null);
        bind(undefined);
        setSubject('');
      }
    } finally {
      editingHistory.current = false;
    }
  }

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

  async function searchAndSend(text: string, doc: StudyDocument) {
    if (!config || request.current || editingHistory.current) return false;
    const controller = new AbortController();
    request.current = controller;
    check(true);
    setError(null);
    try {
      const data = await readDocument(doc, controller.signal);
      if (controller.signal.aborted) return false;
      const teaching = !!subject && text === prompt && !messages.length;
      const source = teaching && pointRef ? resolve(data, pointRef) : undefined;
      if (teaching && pointRef && !source)
        throw new MaterialError('学习资料已变化，请重新选择资料后再发送。');
      const hits = source
        ? [source]
        : materialHits(
            data,
            teaching ? subject : text,
            messages.at(-1)?.references,
            teaching,
          );
      if (!hits.length) {
        setError('没有匹配的原文。试试题号、资料中的关键词，或取消关联。');
        return false;
      }
      const mode = await new Promise<'cancel' | 'local' | 'ai'>(finish =>
        Alert.alert(
          '已找到 ' + hits.length + ' 段原文',
          '本机查看不联网。AI 解读将向 ' +
            new URL(modelEndpoint(config.endpoint)).hostname +
            ' 发送本次问题和命中的 PDF 片段，可能产生费用。',
          [
            { text: '取消', style: 'cancel', onPress: () => finish('cancel') },
            { text: '本机查看', onPress: () => finish('local') },
            { text: 'AI 解读', onPress: () => finish('ai') },
          ],
          { cancelable: true, onDismiss: () => finish('cancel') },
        ),
      );
      if (mode === 'cancel' || controller.signal.aborted) return false;
      request.current = null;
      return send(text, {
        refs: hits.map(p => citation(data, p)),
        local: mode === 'local' ? localAnswer(hits) : undefined,
        content: groundedPrompt(text, hits),
      });
    } catch (e) {
      setError(
        e instanceof MaterialError
          ? e.message
          : '无法读取资料，请检查 PDF 后重试。',
      );
      return false;
    } finally {
      if (request.current === controller) request.current = null;
      check(false);
    }
  }

  function send(
    text: string,
    context?: { refs: Citation[]; local?: string; content: string },
  ) {
    if (!config || request.current || editingHistory.current || !text.trim())
      return false;
    const controller = new AbortController();
    request.current = controller;
    const threadId = current?.id ?? newCommandId();
    const exchange = {
      references: context?.refs,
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
        material,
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
        if (context?.local) {
          answer = context.local;
          failure = null;
          return;
        }
        await askModel(
          activeConfig,
          [
            ...(context ? [] : messages)
              .filter(item => item.answer && !item.failed && !item.references)
              .flatMap(item => [
                { role: 'user' as const, content: item.question },
                { role: 'assistant' as const, content: item.answer },
              ]),
            { role: 'user', content: context?.content ?? exchange.question },
          ],
          controller.signal,
          delta => {
            answer += delta;
            setThreads(
              snapshot({
                ...exchange,
                answer: context
                  ? validCitations(answer, context.refs.length)
                  : answer,
                failed: null,
              }),
            );
          },
        );
        if (context) answer = validCitations(answer, context.refs.length);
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
  if (loadFailed)
    return (
      <FormScreen title="无法读取本机数据">
        <ErrorNotice message="请确认设备已解锁，然后重试。现有配置和会话不会被覆盖。" />
        <Action
          title="重试"
          onPress={() => {
            setLoading(true);
            setLoadFailed(false);
            setAttempt(n => n + 1);
          }}
        />
        {openServer && (
          <Action title="DeepTutor · Server address" tone="secondary" onPress={openServer} />
        )}
      </FormScreen>
    );
  if (!config || panel === 'settings')
    return (
      <LocalSettings
        configured={!!config}
        close={() => setPanel('chat')}
        openServer={openServer}
      >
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
      </LocalSettings>
    );
  function openChat(id: string | null) {
    setPrompt('');
    setPointRef(undefined);
    setSubject('');
    bind(threads.find(t => t.id === id)?.material);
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
        initialDraft={prompt}
        title={current ? titleOf(current) : config.model}
        messages={messages}
        running={running}
        error={error}
        checking={checking}
        material={material}
        onMaterial={doc => {
          setPointRef(undefined);
          bind(doc);
          setError(null);
          if (current)
            editHistory(items =>
              items.map(t =>
                t.id === current.id ? { ...t, material: doc } : t,
              ),
            ).catch(() => {
              bind(current.material);
              setError('关联资料保存失败。');
            });
        }}
        onSend={text => (material ? searchAndSend(text, material) : send(text))}
        onStop={() => request.current?.abort()}
        onNewChat={() => openChat(null)}
        onOpenSettings={() => setPanel('settings')}
        onOpenHistory={() => setPanel('history')}
      />
      {panel === 'history' ? (
        <LocalHistoryDrawer
          navigate={setPanel}
          sessions={threads.map(thread => ({
            ...thread,
            title: titleOf(thread),
          }))}
          currentSessionId={selected}
          onClose={() => setPanel('chat')}
          onOpen={openChat}
          onNewChat={() => openChat(null)}
          onRename={(id, title) =>
            editHistory(items =>
              items.map(item => (item.id === id ? { ...item, title } : item)),
            )
          }
          onSetPinned={(id, pinned) =>
            editHistory(items =>
              items.map(item => (item.id === id ? { ...item, pinned } : item)),
            )
          }
          onDelete={id =>
            editHistory(items => items.filter(item => item.id !== id))
          }
        />
      ) : null}
      {panel !== 'chat' && panel !== 'history' ? (
        <StudyHub
          config={config}
          page={panel}
          close={() => setPanel('chat')}
          start={(text, doc, topic, reference) => {
            openChat(null);
            bind(doc);
            setPointRef(reference);
            setSubject(topic ?? '');
            setPrompt(text);
          }}
        />
      ) : null}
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
