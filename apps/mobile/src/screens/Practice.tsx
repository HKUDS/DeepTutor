import { Reference, MaterialLink } from './MaterialLink';
import { readDocument, MaterialError } from '../services/studyDocument';
import { materialPaper, originalQuestions } from '../services/materialPractice';
import {
  GestureDetector,
  GestureHandlerRootView,
  usePanGesture,
} from 'react-native-gesture-handler';
import { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Screen } from '../components/Screen';
import { MarkdownMessage } from '../features/chat/render/MarkdownMessage';
import { useTheme } from '../theme/useTheme';
import {
  correct,
  generate,
  limit,
  persist,
  stats,
  submit,
  type Paper,
  type Topic,
} from '../services/localPractice';
import { modelEndpoint, type ModelConfig } from '../services/directModel';

function Reading({ text }: { text: string }) {
  const [open, toggle] = useState(false);
  const t = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ expanded: open }}
      style={[s.card, { backgroundColor: t.secondary, borderColor: t.border }]}
      onPress={() => toggle(!open)}
    >
      <Text style={{ color: t.primary }}>
        {open ? '收起材料' : '展开阅读材料'}
      </Text>
      <Text numberOfLines={open ? undefined : 2} style={{ color: t.text }}>
        {text}
      </Text>
    </Pressable>
  );
}

export function Practice({
  link,
  config,
  topics,
  papers,
  update,
  close,
  rating,
}: {
  config: ModelConfig;
  topics: Topic[];
  link: (id: string, doc?: Topic['material']) => Promise<void>;
  papers: Paper[];
  update: (p: Paper) => void;
  close: () => void;
  rating: (id: string) => React.ReactNode;
}) {
  const t = useTheme(),
    ink = { color: t.text },
    accent = { color: t.primary },
    muted = { color: t.muted },
    card = [s.card, { backgroundColor: t.surface, borderColor: t.border }];
  const [count, set] = useState('10'),
    [history, show] = useState(false),
    [paper, open] = useState<Paper>(),
    [index, jump] = useState(0),
    [answers, choose] = useState<string[]>([]),
    [pending, wait] = useState<Topic>(),
    [error, report] = useState('');
  const controller = useRef<AbortController | null>(null),
    lock = useRef(false),
    active = useRef<Paper | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  function display(p: Paper) {
    active.current = p;
    open(p);
    choose([]);
    jump(0);
    report('');
  }
  function back() {
    if (lock.current) return;
    report('');
    if (controller.current) {
      controller.current.abort();
      controller.current = null;
      wait(undefined);
    } else if (paper) {
      active.current = null;
      open(undefined);
      choose([]);
    } else if (history) show(false);
    else close();
  }
  async function begin(topic: Topic) {
    if (controller.current || lock.current) return;
    const saved = papers.find(p => p.topic.id === topic.id && !p.finished);
    if (saved) {
      display(saved);
      return;
    }
    if (!/^[1-9]\d?$/.test(count) || Number(count) > limit) {
      report('请输入 1 至 ' + limit + ' 的整数。');
      return;
    }
    const c = new AbortController();
    controller.current = c;
    wait(topic);
    report('');
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      let p: Paper;
      if (topic.material) {
        const data = await readDocument(topic.material, c.signal);
        if (c.signal.aborted) return;
        const available = originalQuestions(data, topic, papers).length;
        const take = Math.min(available, Number(count));
        const mode = await new Promise<'original' | 'ai' | 'cancel'>(done =>
          Alert.alert(
            '使用关联资料练习',
            topic.material!.name +
              (take
                ? '\n可在本机抽取 ' + available + ' 道原卷单选。'
                : '\n未找到可直接作答的文字单选题。') +
              'AI 出题会向 ' +
              new URL(modelEndpoint(config.endpoint)).hostname +
              ' 发送路径主题、近期普通练习摘要和最多 4 段原文，可能产生费用。',
            [
              { text: '取消', style: 'cancel', onPress: () => done('cancel') },
              ...(take
                ? [
                    {
                      text: '原卷单选 · ' + take + ' 题',
                      onPress: () => done('original'),
                    },
                  ]
                : []),
              { text: 'AI 出题', onPress: () => done('ai') },
            ],
            { cancelable: true, onDismiss: () => done('cancel') },
          ),
        );
        if (mode === 'cancel' || c.signal.aborted) return;
        timer = setTimeout(() => c.abort(), 120000);
        p = await materialPaper(
          config,
          topic,
          mode === 'original' ? take : Number(count),
          papers,
          c.signal,
          data,
          mode,
        );
      } else {
        timer = setTimeout(() => c.abort(), 120000);
        p = await generate(config, topic, Number(count), papers, c.signal);
      }
      if (controller.current !== c) return;
      lock.current = true;
      await persist(p);
      update(p);
      display(p);
    } catch (failure) {
      if (controller.current === c)
        report(
          failure instanceof MaterialError
            ? failure.message
            : '未能生成并保存完整试卷，请检查网络、模型配置与本机空间，或减少题量后重新选择路径。',
        );
    } finally {
      clearTimeout(timer);
      if (controller.current === c) {
        controller.current = null;
        wait(undefined);
        lock.current = false;
      }
    }
  }
  async function answer(p: Paper, a: string[]) {
    if (lock.current || active.current !== p || p.finished) return;
    lock.current = true;
    try {
      const next = submit(p, a);
      await persist(next);
      update(next);
      display(next);
    } catch {
      report('未能保存答案，请重试。');
    } finally {
      lock.current = false;
    }
  }
  const review = !!paper?.finished;
  const n = review ? index : paper?.responses.length ?? 0;
  const q = paper?.questions[n];
  const swipe = usePanGesture({
    enabled: review,
    activeOffsetX: [-18, 18],
    failOffsetY: [-16, 16],
    runOnJS: true,
    onDeactivate: event => {
      if (review && paper && Math.abs(event.translationX) > 40)
        jump(
          Math.max(
            0,
            Math.min(
              paper.questions.length - 1,
              index + (event.translationX < 0 ? 1 : -1),
            ),
          ),
        );
    },
  });
  const button = (label: string, fn: () => void, disabled = false) => (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      disabled={disabled}
      onPress={fn}
      style={[s.button, { backgroundColor: t.secondary }]}
    >
      <Text style={[s.label, disabled ? muted : accent]}>{label}</Text>
    </Pressable>
  );
  return (
    <Modal visible onRequestClose={back}>
      <GestureHandlerRootView unstable_forceActive style={s.flex}>
        <Screen>
          <View style={[s.row, s.header]}>
            <Pressable accessibilityLabel="返回" hitSlop={12} onPress={back}>
              <Text style={[s.arrow, ink]}>‹</Text>
            </Pressable>
            <Text numberOfLines={1} style={[s.title, s.center, ink]}>
              {review
                ? '答案解析'
                : paper?.topic.name ?? (history ? '练习记录' : '练习')}
            </Text>
            {paper ? (
              <Text style={muted}>
                {n + 1}/{paper.questions.length}
              </Text>
            ) : !history && !pending ? (
              <Pressable
                hitSlop={10}
                onPress={() => {
                  report('');
                  show(true);
                }}
              >
                <Text style={accent}>练习记录</Text>
              </Pressable>
            ) : null}
          </View>
          <GestureDetector gesture={swipe}>
            <View collapsable={false} style={s.flex}>
              <ScrollView
                key={
                  paper
                    ? paper.id + ':' + n + ':' + review
                    : history
                    ? 'history'
                    : 'start'
                }
                keyboardShouldPersistTaps="handled"
                contentContainerStyle={s.body}
              >
                {!!error && <Text style={{ color: t.error }}>{error}</Text>}
                {pending ? (
                  <>
                    <ActivityIndicator color={t.primary} />
                    <Text style={ink}>正在为「{pending.name}」出题…</Text>
                    {button('取消', back)}
                  </>
                ) : paper && q ? (
                  <>
                    <Text style={muted}>
                      {
                        { single: '单选题', multi: '多选题', blank: '填空题' }[
                          q.type
                        ]
                      }
                    </Text>
                    {q.reading && <Reading text={q.reading} />}
                    <MarkdownMessage text={q.stem} streaming={false} />
                    {q.options.map((option, i) => {
                      const letter = String.fromCharCode(65 + i),
                        selected = (
                          review ? paper.responses[n] : answers
                        ).includes(letter);
                      const highlight = review
                        ? q.answer.includes(letter)
                        : selected;
                      return (
                        <Pressable
                          accessibilityRole="button"
                          accessibilityLabel={letter + ' ' + option}
                          accessibilityState={{ selected }}
                          key={letter}
                          disabled={review}
                          style={[
                            card,
                            s.row,
                            highlight && {
                              borderColor: t.primary,
                              backgroundColor: t.secondary,
                            },
                          ]}
                          onPress={() => {
                            if (q.type === 'single') {
                              answer(paper, [letter]);
                              return;
                            }
                            choose(old =>
                              old.includes(letter)
                                ? old.filter(x => x !== letter)
                                : [...old, letter],
                            );
                          }}
                        >
                          <Text style={[s.label, highlight ? accent : muted]}>
                            {letter}
                          </Text>
                          <View style={s.flex}>
                            <MarkdownMessage text={option} streaming={false} />
                          </View>
                          {selected && <Text style={accent}>✓</Text>}
                        </Pressable>
                      );
                    })}
                    {review ? (
                      <>
                        <View style={card}>
                          <Text style={[s.label, ink]}>
                            你的答案　{paper.responses[n].join('、')}　
                            {correct(q, paper.responses[n]) ? '✓' : '×'}
                          </Text>
                          <Text style={accent}>
                            参考答案　{q.answer.join(' / ')}
                          </Text>
                        </View>
                        <Text style={[s.title, ink]}>解析</Text>
                        <MarkdownMessage
                          text={q.explanation}
                          streaming={false}
                        />
                        {q.reference && (
                          <Reference
                            key={paper.id + ':' + n}
                            source={q.reference}
                            n={1}
                          />
                        )}
                        <Text style={muted}>
                          本组答对 {stats([paper]).right} /{' '}
                          {paper.questions.length} 题 ·{' '}
                          {stats([paper]).accuracy}
                        </Text>
                        <View style={s.row}>
                          {button('上一题', () => jump(index - 1), index === 0)}
                          {index + 1 === paper.questions.length
                            ? button('完成', back)
                            : button('下一题', () => jump(index + 1))}
                        </View>
                      </>
                    ) : (
                      <>
                        {q.type === 'blank' && (
                          <TextInput
                            accessibilityLabel="填写答案"
                            placeholder="填写答案"
                            placeholderTextColor={t.muted}
                            style={[card, ink]}
                            value={answers[0] ?? ''}
                            maxLength={200}
                            onChangeText={a => choose([a])}
                          />
                        )}
                        {q.type !== 'single' &&
                          button(
                            n + 1 === paper.questions.length
                              ? '完成练习'
                              : '下一题',
                            () => answer(paper, answers),
                            !answers[0]?.trim(),
                          )}
                      </>
                    )}
                  </>
                ) : history ? (
                  <>
                    {!papers.length && (
                      <Text style={muted}>还没有练习记录</Text>
                    )}
                    {papers.map(p => (
                      <Pressable
                        key={p.id}
                        style={card}
                        onPress={() => display(p)}
                      >
                        <Text style={[s.label, ink]}>{p.topic.name}</Text>
                        <Text style={muted}>
                          {p.finished
                            ? new Date(p.finished).toLocaleString() +
                              ' · ' +
                              stats([p]).accuracy +
                              ' · 查看解析'
                            : '继续作答 ' +
                              p.responses.length +
                              '/' +
                              p.questions.length}
                        </Text>
                      </Pressable>
                    ))}
                  </>
                ) : (
                  <>
                    <View style={[card, s.row]}>
                      <Text style={[s.flex, ink]}>题目数量</Text>
                      {button('−', () =>
                        set(
                          String(
                            Math.max(1, Math.min(limit, Number(count) - 1)),
                          ),
                        ),
                      )}
                      <TextInput
                        accessibilityLabel="题目数量"
                        keyboardType="number-pad"
                        maxLength={2}
                        style={[s.number, ink]}
                        value={count}
                        onChangeText={v => set(v.replace(/\D/g, ''))}
                      />
                      {button('＋', () =>
                        set(String(Math.min(limit, Number(count) + 1))),
                      )}
                    </View>
                    <Text style={[s.title, ink]}>选择学习路径</Text>
                    <Text style={muted}>
                      {topics.length
                        ? '关联 PDF 可选原卷单选或 AI 出题。其他路径由模型出题，未完成的练习直接续答。'
                        : '请先返回精通之路添加学习路径。'}
                    </Text>
                    {topics.map(topic => {
                      const pendingPaper = papers.find(
                        p => p.topic.id === topic.id && !p.finished,
                      );
                      return (
                        <View key={topic.id} style={card}>
                          <Pressable
                            accessibilityRole="button"
                            style={s.row}
                            onPress={() => begin(topic)}
                          >
                            <View style={s.flex}>
                              <Text style={[s.label, ink]}>{topic.name}</Text>
                              {rating(topic.id)}
                            </View>
                            <Text style={accent}>
                              {pendingPaper ? '继续练习' : '›'}
                            </Text>
                          </Pressable>
                          {pendingPaper ? (
                            pendingPaper.topic.material && (
                              <Text numberOfLines={1} style={muted}>
                                原练习 · {pendingPaper.topic.material.name}
                              </Text>
                            )
                          ) : (
                            <MaterialLink
                              value={topic.material}
                              label={'关联资料 · ' + topic.name}
                              change={doc => link(topic.id, doc)}
                            />
                          )}
                        </View>
                      );
                    })}
                  </>
                )}
              </ScrollView>
            </View>
          </GestureDetector>
        </Screen>
      </GestureHandlerRootView>
    </Modal>
  );
}
const s = StyleSheet.create({
  body: { padding: 17, gap: 15, paddingBottom: 52 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  header: { paddingHorizontal: 20, minHeight: 58 },
  title: { fontSize: 19, fontWeight: '700' },
  center: { flex: 1, textAlign: 'center' },
  label: { fontSize: 17, fontWeight: '600' },
  arrow: { fontSize: 34 },
  flex: { flex: 1 },
  button: {
    minWidth: 42,
    minHeight: 42,
    paddingHorizontal: 12,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
  },
  card: {
    padding: 15,
    gap: 9,
    borderRadius: 17,
    borderWidth: StyleSheet.hairlineWidth,
  },
  number: { textAlign: 'center', fontSize: 18, minWidth: 38 },
});
