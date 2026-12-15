import { useEffect, useRef, useState } from 'react';
import {
  StyleSheet,
  ActivityIndicator,
  Alert,
  Keyboard,
  Modal,
  NativeModules,
  Pressable,
  ScrollView,
  Text,
  TextInput,
  View,
} from 'react-native';
import { loadDocumentIndex } from '../services/documentIndex';
import { Screen } from '../components/Screen';
import { MarkdownMessage } from '../features/chat/render/MarkdownMessage';
import {
  askModel,
  type ModelConfig,
  modelEndpoint,
} from '../services/directModel';
import {
  groundedPrompt,
  localAnswer,
  retrieve,
  type DocumentIndex,
  type Passage,
} from '../services/documentSearch';
import { useTheme } from '../theme/useTheme';

type Turn = {
  question: string;
  hits: Passage[];
  answer: string;
  ai?: string;
  error?: string;
};

function Source({ hit, n, name }: { hit: Passage; n: number; name: string }) {
  const t = useTheme();
  const [open, set] = useState(false);
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ expanded: open }}
      onPress={() => set(!open)}
      style={[
        styles.source,
        { borderColor: t.border, backgroundColor: t.surface },
      ]}
    >
      <Text style={[styles.emphasis, { color: t.primary }]}>
        [{n}]　PDF 第 {hit.page} 页　{open ? '收起' : '查看原文'}
      </Text>
      {open && (
        <Text style={[styles.filename, { color: t.muted }]}>{name}</Text>
      )}
      <Text
        numberOfLines={open ? undefined : 2}
        style={[styles.excerpt, { color: t.text }]}
      >
        {hit.text}
      </Text>
    </Pressable>
  );
}

export function DocumentChat({
  name,
  uri,
  config,
  close,
}: {
  name: string;
  uri: string;
  config: ModelConfig;
  close: () => void;
}) {
  const t = useTheme(),
    ink = { color: t.text },
    muted = { color: t.muted };
  const [index, setIndex] = useState<DocumentIndex>(),
    [error, fail] = useState(''),
    [attempt, retry] = useState(0);
  const [draft, edit] = useState(''),
    [turns, update] = useState<Turn[]>([]),
    [busy, run] = useState(false);
  const request = useRef<AbortController | null>(null),
    list = useRef<ScrollView>(null),
    stick = useRef(true);
  const [status, setStatus] = useState('正在读取本机索引…');
  useEffect(() => {
    let live = true;
    async function prepare() {
      fail('');
      if (!NativeModules.LocalPdf) {
        fail('请使用支持本地 PDF 解析的 Android 安装包。');
        return;
      }
      try {
        const loaded = await loadDocumentIndex(
          NativeModules.LocalPdf,
          uri,
          () => live,
          () => setStatus('正在手机上解析 PDF 并建立索引…'),
        );
        if (!live || !loaded) return;
        const data = loaded.index;
        setStatus(loaded.status);
        if (!data.passages.length) fail('没有提取到文字。暂不支持扫描件识别。');
        else setIndex(data);
      } catch (e) {
        if (live)
          fail(
            (e as { code?: string }).code === 'LIMIT'
              ? '文件超过本机处理上限（32 MB、300 页或 50 万字符）。'
              : '解析失败，请检查文件是否损坏、加密或已被移除。',
          );
      }
    }
    prepare();
    return () => {
      live = false;
      request.current?.abort();
      request.current = null;
    };
  }, [uri, attempt]);

  function send(raw: string) {
    const question = raw.trim();
    if (!question || !index || request.current) return;
    const hits = retrieve(index, question, turns[turns.length - 1]?.hits);
    stick.current = true;
    update([...turns, { question, hits, answer: localAnswer(hits) }]);
    edit('');
    Keyboard.dismiss();
  }

  async function explain(turn: Turn) {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    run(true);
    stick.current = true;
    function patch(value: Partial<Turn>) {
      if (request.current === controller)
        update([...turns.slice(0, -1), { ...turn, ...value }]);
    }
    const timer = setTimeout(() => controller.abort(), 120000);
    let answer = '';
    try {
      patch({ error: undefined, ai: '' });
      await askModel(
        config,
        [{ role: 'user', content: groundedPrompt(turn.question, turn.hits) }],
        controller.signal,
        chunk => {
          answer += chunk;
          patch({
            ai: answer.replace(/\[(\d+)\]/g, (tag, id) =>
              Number(id) > 0 && Number(id) <= turn.hits.length
                ? tag
                : '[未核实]',
            ),
            error: undefined,
          });
        },
      );
    } catch {
      patch({
        ai: '',
        error: controller.signal.aborted
          ? '解读已停止或超时。'
          : '解读失败，请检查网络和模型配置。',
      });
    } finally {
      clearTimeout(timer);
      if (request.current === controller) {
        request.current = null;
        run(false);
      }
    }
  }

  function confirm(turn: Turn) {
    Alert.alert(
      '使用 AI 解读？',
      '将向 ' +
        new URL(modelEndpoint(config.endpoint)).hostname +
        ' 发送本次问题和下方引用的 ' +
        turn.hits.length +
        ' 段原文，可能产生模型费用。',
      [
        { text: '取消', style: 'cancel' },
        { text: '发送片段', onPress: () => explain(turn) },
      ],
    );
  }

  const sample = index?.passages.find(
    p => p.number && /正确答案\s*:/.test(p.text),
  );
  return (
    <Modal visible onRequestClose={close} animationType="slide">
      <Screen>
        <View style={styles.header}>
          <Pressable
            accessibilityLabel="返回资料空间"
            onPress={close}
            style={[styles.back, { backgroundColor: t.secondary }]}
          >
            <Text style={[ink, styles.arrow]}>‹</Text>
          </Pressable>
          <View style={styles.heading}>
            <Text numberOfLines={1} style={[ink, styles.title]}>
              {name}
            </Text>
            <Text style={muted}>
              {index
                ? '本机问答 · ' +
                  index.pages +
                  ' 页 · ' +
                  index.passages.length +
                  ' 个片段 · ' +
                  status
                : '本机问答'}
            </Text>
          </View>
        </View>
        <ScrollView
          ref={list}
          keyboardShouldPersistTaps="handled"
          contentContainerStyle={styles.content}
          onScrollBeginDrag={() => {
            stick.current = false;
          }}
          onScrollEndDrag={({ nativeEvent: e }) => {
            stick.current =
              e.contentOffset.y + e.layoutMeasurement.height >=
              e.contentSize.height - 50;
          }}
          onContentSizeChange={() => {
            if (stick.current) list.current?.scrollToEnd({ animated: false });
          }}
        >
          {error ? (
            <View style={styles.retry}>
              <Text style={ink}>{error}</Text>
              <Pressable onPress={() => retry(attempt + 1)}>
                <Text style={{ color: t.primary }}>重新解析</Text>
              </Pressable>
            </View>
          ) : !index ? (
            <View style={styles.group}>
              <ActivityIndicator color={t.primary} />
              <Text style={[muted, styles.center]}>{status}</Text>
            </View>
          ) : !turns.length ? (
            <View style={styles.intro}>
              <Text style={[ink, styles.headline]}>想查哪一段？</Text>
              <Text style={[muted, styles.description]}>
                输入关键词或题号，查找原文和页码。默认仅在本机检索，退出后清除本次问答。
              </Text>
              {sample && (
                <Pressable
                  style={[styles.sample, { backgroundColor: t.secondary }]}
                  onPress={() =>
                    send('第' + sample.number + '题的正确答案是什么？')
                  }
                >
                  <Text style={{ color: t.primary }}>
                    第{sample.number}题的正确答案是什么？
                  </Text>
                </Pressable>
              )}
            </View>
          ) : null}
          {turns.map((turn, i) => (
            <View key={i} style={styles.group}>
              <Text
                style={[ink, styles.question, { backgroundColor: t.secondary }]}
              >
                {turn.question}
              </Text>
              <Text selectable style={[ink, styles.response]}>
                {turn.answer}
              </Text>
              {turn.hits.map((p, j) => (
                <Source key={j} hit={p} n={j + 1} name={name} />
              ))}
              {turn.ai ? (
                <MarkdownMessage
                  text={turn.ai}
                  streaming={busy && i === turns.length - 1}
                />
              ) : null}
              {turn.error && (
                <Text style={{ color: t.error }}>{turn.error}</Text>
              )}
              {i === turns.length - 1 &&
                turn.hits.length > 0 &&
                !turn.ai &&
                !busy && (
                  <Pressable
                    style={styles.explain}
                    onPress={() => confirm(turn)}
                  >
                    <Text style={[styles.emphasis, { color: t.primary }]}>
                      AI 解读 · 发送引用片段 ↗
                    </Text>
                  </Pressable>
                )}
            </View>
          ))}
          {busy && (
            <Pressable onPress={() => request.current?.abort()}>
              <Text style={{ color: t.primary }}>正在解读 · 停止</Text>
            </Pressable>
          )}
        </ScrollView>
        {index && (
          <View
            style={[
              styles.composer,
              { borderColor: t.border, backgroundColor: t.surface },
            ]}
          >
            <TextInput
              value={draft}
              onChangeText={edit}
              onSubmitEditing={() => send(draft)}
              maxLength={800}
              returnKeyType="search"
              placeholder="问这份 PDF，或输入题号"
              placeholderTextColor={t.muted}
              style={[ink, styles.input]}
            />
            <Pressable
              accessibilityLabel="发送问题"
              disabled={busy || !draft.trim()}
              onPress={() => send(draft)}
              style={[
                styles.send,
                { backgroundColor: t.primary },
                (busy || !draft.trim()) && styles.disabled,
              ]}
            >
              <Text style={[styles.sendIcon, { color: t.onPrimary }]}>↑</Text>
            </Pressable>
          </View>
        )}
      </Screen>
    </Modal>
  );
}

const styles = StyleSheet.create({
  source: { padding: 14, gap: 7, borderRadius: 16, borderWidth: 1 },
  emphasis: { fontWeight: '600' },
  filename: { fontSize: 13 },
  excerpt: { lineHeight: 23, fontSize: 15 },
  header: { flexDirection: 'row', alignItems: 'center', padding: 14, gap: 12 },
  back: {
    borderRadius: 24,
    width: 44,
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  arrow: { fontSize: 26 },
  heading: { flex: 1, gap: 4 },
  title: { fontSize: 17, fontWeight: '600' },
  content: { padding: 18, gap: 24 },
  retry: { gap: 16 },
  group: { gap: 12 },
  center: { textAlign: 'center' },
  intro: { gap: 14, paddingTop: 30 },
  headline: { fontSize: 23, fontWeight: '700' },
  description: { lineHeight: 23 },
  sample: { alignSelf: 'flex-start', padding: 14, borderRadius: 18 },
  question: {
    alignSelf: 'flex-end',
    padding: 14,
    borderRadius: 18,
    fontSize: 16,
    maxWidth: '90%',
  },
  response: { fontSize: 16, lineHeight: 25 },
  explain: { alignSelf: 'flex-start', paddingVertical: 10 },
  composer: {
    flexDirection: 'row',
    alignItems: 'center',
    margin: 14,
    padding: 7,
    borderWidth: 1,
    borderRadius: 26,
  },
  input: { flex: 1, paddingHorizontal: 12, fontSize: 16 },
  send: {
    width: 42,
    height: 42,
    borderRadius: 21,
    alignItems: 'center',
    justifyContent: 'center',
  },
  sendIcon: { fontSize: 22 },
  disabled: { opacity: 0.5 },
});
