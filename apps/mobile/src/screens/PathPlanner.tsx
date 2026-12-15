import { useEffect, useRef, useState } from 'react';
import {
  Alert,
  Keyboard,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { modelEndpoint, type ModelConfig } from '../services/directModel';
import {
  makePlan,
  PlanError,
  type Plan,
  type Point,
  type Lesson,
  type PlanInput,
} from '../services/pathPlan';
import {
  MaterialError,
  sameDoc,
  type StudyDocument,
} from '../services/studyDocument';
import { useTheme } from '../theme/useTheme';
import { MaterialLink, Reference } from './MaterialLink';

export function Curriculum({
  lessons,
  learn,
  last,
  material,
}: {
  lessons: Lesson[];
  learn?: (point: Point) => void;
  last?: string;
  material?: StudyDocument;
}) {
  const t = useTheme();
  return (
    <>
      {lessons.map((lesson, i) => (
        <View
          key={lesson.name}
          style={[
            s.module,
            { backgroundColor: t.surface, borderColor: t.border },
          ]}
        >
          <Text style={[s.title, { color: t.text }]}>
            {String(i + 1).padStart(2, '0')}　{lesson.name}
          </Text>
          {lesson.points.map(point => (
            <View key={point.name}>
              <Pressable
                accessibilityRole={learn ? 'button' : undefined}
                disabled={!learn}
                style={[s.point, { borderColor: t.border }]}
                onPress={() => learn?.(point)}
              >
                <View style={s.flex}>
                  <Text style={[s.name, { color: t.text }]}>{point.name}</Text>
                  <Text style={[s.goal, { color: t.muted }]}>{point.goal}</Text>
                </View>
                {learn && (
                  <Text style={{ color: t.primary }}>
                    {last === point.name ? '继续' : '›'}
                  </Text>
                )}
              </Pressable>
              {point.reference && sameDoc(material, point.reference.doc) && (
                <Reference n={1} source={point.reference} />
              )}
            </View>
          ))}
        </View>
      ))}
    </>
  );
}

export function PathPlanner({
  config,
  initial,
  save,
}: {
  config: ModelConfig;
  initial?: PlanInput;
  save: (input: PlanInput, lessons?: Lesson[]) => void;
}) {
  const t = useTheme();
  const [name, setName] = useState(initial?.topic ?? '');
  const [material, bind] = useState(initial?.material);
  const [plan, preview] = useState<Plan>();
  const [title, rename] = useState('');
  const [busy, wait] = useState(false);
  const [error, report] = useState('');
  const request = useRef<AbortController | null>(null);
  useEffect(
    () => () => {
      request.current?.abort();
      request.current = null;
    },
    [],
  );
  const topic = name.trim();
  const enabled = !!topic || !!material;
  async function generate() {
    if (!enabled || request.current) return;
    const c = new AbortController();
    request.current = c;
    wait(true);
    report('');
    const timer = setTimeout(() => c.abort(), 90000);
    try {
      const result = await makePlan(config, { topic, material }, c.signal);
      if (request.current !== c) return;
      preview(result);
      rename(initial?.topic ?? result.name);
    } catch (e) {
      if (request.current === c)
        report(
          c.signal.aborted
            ? '生成超时，请稍后重试。'
            : e instanceof MaterialError || e instanceof PlanError
            ? e.message
            : '生成失败，请检查网络、模型配置或关联资料后重试。',
        );
    } finally {
      clearTimeout(timer);
      if (request.current === c) {
        request.current = null;
        wait(false);
      }
    }
  }
  function confirm() {
    Keyboard.dismiss();
    Alert.alert(
      '生成学习路径？',
      '将向 ' +
        new URL(modelEndpoint(config.endpoint)).hostname +
        ' 发送' +
        (topic ? '学习主题' : '') +
        (material ? (topic ? '和' : '') + '最多 4 段 PDF 原文' : '') +
        '，可能产生模型费用。生成后可预览再保存。',
      [
        { text: '取消', style: 'cancel' },
        { text: '确认生成', onPress: generate },
      ],
    );
  }
  function stop() {
    request.current?.abort();
    request.current = null;
    wait(false);
  }
  const accent = { color: t.primary };
  const action = [s.action, { backgroundColor: t.secondary }];
  return (
    <>
      <Text style={[s.title, { color: t.text }]}>
        {plan ? '路径预览' : initial ? '为现有路径规划知识点' : '想学什么？'}
      </Text>
      {initial ? (
        <Text style={[s.name, { color: t.text }]}>{initial.topic}</Text>
      ) : (
        <TextInput
          autoFocus={!plan}
          accessibilityLabel={plan ? '路径名称' : '名称'}
          placeholder={plan ? '路径名称' : '学习主题，例如「行测资料分析」'}
          placeholderTextColor={t.muted}
          maxLength={80}
          style={[
            s.input,
            {
              backgroundColor: t.surface,
              borderColor: t.border,
              color: t.text,
            },
          ]}
          editable={!busy}
          value={plan ? title : name}
          onChangeText={plan ? rename : setName}
        />
      )}
      {!plan && !initial && (
        <MaterialLink value={material} disabled={busy} change={bind} />
      )}
      {(initial || plan) && material && (
        <Text numberOfLines={2} style={{ color: t.muted }}>
          PDF · {material.name}
        </Text>
      )}
      {!!error && <Text style={{ color: t.error }}>{error}</Text>}
      {busy ? (
        <Pressable accessibilityRole="button" style={action} onPress={stop}>
          <Text style={accent}>正在规划学习顺序…　停止</Text>
        </Pressable>
      ) : plan ? (
        <>
          <Text style={{ color: t.muted }}>
            AI 生成 · 请核对知识点和学习目标
          </Text>
          <Curriculum material={material} lessons={plan.lessons} />
          <Pressable
            accessibilityRole="button"
            disabled={!title.trim()}
            onPress={() =>
              save({ topic: title.trim(), material }, plan.lessons)
            }
            style={action}
          >
            <Text style={[s.name, accent]}>保存学习路径</Text>
          </Pressable>
          <View style={s.row}>
            <Pressable
              accessibilityRole="button"
              style={s.secondary}
              onPress={() => {
                preview(undefined);
                report('');
              }}
            >
              <Text style={{ color: t.muted }}>返回修改</Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              style={s.secondary}
              onPress={confirm}
            >
              <Text style={accent}>重新生成</Text>
            </Pressable>
          </View>
        </>
      ) : (
        <>
          <Text style={[s.goal, { color: t.muted }]}>
            {material
              ? 'AI 会参考本机检索到的资料片段，按学习顺序安排知识点。'
              : 'AI 会按学习顺序规划模块、知识点和学习目标。'}
          </Text>
          <Pressable
            accessibilityRole="button"
            disabled={!enabled}
            style={action}
            onPress={confirm}
          >
            <Text style={[s.name, { color: enabled ? t.primary : t.muted }]}>
              AI 生成学习路径
            </Text>
          </Pressable>
          {!initial && (
            <Pressable
              accessibilityRole="button"
              disabled={!topic}
              onPress={() => save({ topic, material })}
              style={s.secondary}
            >
              <Text style={{ color: t.muted }}>仅保存主题</Text>
              <Text style={{ color: topic ? t.primary : t.muted }}>创建</Text>
            </Pressable>
          )}
        </>
      )}
    </>
  );
}
const s = StyleSheet.create({
  module: { borderWidth: 1, borderRadius: 18, padding: 16, gap: 10 },
  title: { fontWeight: '700', fontSize: 18 },
  name: { fontSize: 16, fontWeight: '600' },
  goal: { fontSize: 14, lineHeight: 21 },
  point: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingTop: 14,
    paddingBottom: 5,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  flex: { flex: 1, gap: 5 },
  input: {
    paddingHorizontal: 16,
    minHeight: 50,
    borderRadius: 16,
    borderWidth: 1,
    fontSize: 16,
  },
  action: { padding: 16, borderRadius: 18, alignItems: 'center' },
  secondary: {
    minHeight: 46,
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingHorizontal: 12,
  },
  row: { flexDirection: 'row', justifyContent: 'space-between' },
});
