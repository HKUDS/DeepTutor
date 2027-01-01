import { useState } from 'react';
import {
  Alert,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Screen } from '../components/Screen';
import { useTheme } from '../theme/useTheme';
import {
  listDocuments,
  readDocument,
  resolve,
  sameDoc,
  type Citation,
  type StudyDocument,
} from '../services/studyDocument';

export function MaterialLink({
  value,
  change,
  disabled,
  compact,
  label = '关联资料',
}: {
  value?: StudyDocument;
  change: (doc?: StudyDocument) => void;
  disabled?: boolean;
  compact?: boolean;
  label?: string;
}) {
  const t = useTheme();
  const [items, setItems] =
    useState<Awaited<ReturnType<typeof listDocuments>>>();
  async function open() {
    try {
      setItems(await listDocuments());
    } catch {
      Alert.alert('读取资料失败，请重试。');
    }
  }
  function pick(doc?: StudyDocument) {
    setItems(undefined);
    change(doc);
  }
  return (
    <View style={s.row}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={label}
        style={s.link}
        disabled={disabled}
        onPress={open}
      >
        <Text
          numberOfLines={1}
          style={[compact && s.plus, { color: t.primary }]}
        >
          {value ? 'PDF · ' + value.name : compact ? '＋' : '＋ 关联资料'}
        </Text>
      </Pressable>
      {value && (
        <Pressable
          accessibilityLabel="取消关联资料"
          disabled={disabled}
          onPress={() => change()}
          hitSlop={8}
        >
          <Text style={[s.cross, { color: t.muted }]}>×</Text>
        </Pressable>
      )}
      {items && (
        <Modal
          visible
          animationType="slide"
          onRequestClose={() => setItems(undefined)}
        >
          <Screen>
            <View style={s.bar}>
              <Text style={[s.title, { color: t.text }]}>选择学习资料</Text>
              <Pressable onPress={() => setItems(undefined)}>
                <Text style={{ color: t.primary }}>取消</Text>
              </Pressable>
            </View>
            <ScrollView contentContainerStyle={s.list}>
              {!items.length && (
                <Text style={{ color: t.muted }}>
                  暂无 PDF，请先到「知识库管理」导入资料。
                </Text>
              )}
              {items.map(({ doc, folder }) => (
                <Pressable
                  key={doc.parent + '/' + doc.name}
                  accessibilityRole="button"
                  accessibilityState={{ selected: sameDoc(doc, value) }}
                  style={[
                    s.item,
                    {
                      backgroundColor: t.surface,
                      borderColor: sameDoc(doc, value) ? t.primary : t.border,
                    },
                  ]}
                  onPress={() => pick(doc)}
                >
                  <Text style={[s.name, { color: t.text }]}>{doc.name}</Text>
                  <Text style={{ color: t.muted }}>{folder}</Text>
                </Pressable>
              ))}
            </ScrollView>
          </Screen>
        </Modal>
      )}
    </View>
  );
}

export function Reference({ source, n }: { source: Citation; n: number }) {
  const t = useTheme();
  const [text, set] = useState('');
  async function show() {
    if (text) {
      set('');
      return;
    }
    try {
      const p = resolve(await readDocument(source.doc), source);
      set(p?.text ?? '资料已更换，无法核对原引用。');
    } catch {
      set('资料暂不可用，请检查文件或回收站。');
    }
  }
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ expanded: !!text }}
      style={[s.ref, { backgroundColor: t.secondary }]}
      onPress={show}
    >
      <Text style={{ color: t.primary }}>
        [{n}]　第 {source.page} 页 · {text ? '收起' : '查看原文'}
      </Text>
      <Text numberOfLines={text ? undefined : 1} style={{ color: t.muted }}>
        {source.doc.name}
      </Text>
      {!!text && <Text style={[s.body, { color: t.text }]}>{text}</Text>}
    </Pressable>
  );
}
const s = StyleSheet.create({
  plus: { fontSize: 22, lineHeight: 24 },
  row: {
    flexDirection: 'row',
    gap: 10,
    alignItems: 'center',
    alignSelf: 'flex-start',
    maxWidth: '100%',
    paddingHorizontal: 6,
  },
  link: { paddingVertical: 9, flexShrink: 1 },
  cross: { fontSize: 21, paddingHorizontal: 6 },
  bar: {
    flexDirection: 'row',
    padding: 20,
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  title: { fontSize: 19, fontWeight: '700' },
  name: { fontSize: 16, fontWeight: '600' },
  list: { padding: 16, gap: 12 },
  item: { padding: 16, borderWidth: 1, borderRadius: 16, gap: 8 },
  ref: { padding: 12, borderRadius: 14, marginVertical: 4, gap: 5 },
  body: { fontSize: 15, lineHeight: 23 },
});
