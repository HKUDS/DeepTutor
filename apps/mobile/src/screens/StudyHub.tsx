import { Curriculum, PathPlanner } from './PathPlanner';
import type { PlanInput, Lesson, Point } from '../services/pathPlan';
import { MaterialLink } from './MaterialLink';
import {
  storageKey,
  sameDoc,
  type StudyDocument,
  type Citation,
} from '../services/studyDocument';
import { DocumentChat } from './DocumentChat';
import { Practice } from './Practice';
import { bananas, loadPapers, type Paper } from '../services/localPractice';
import type { ModelConfig } from '../services/directModel';
import AsyncStorage from '@react-native-async-storage/async-storage';
import * as Picker from 'expo-document-picker';
import { File, Paths, Directory } from 'expo-file-system';
import { useEffect, useState, useRef } from 'react';
import {
  Alert,
  NativeModules,
  FlatList,
  Keyboard,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { StudyIcon, type StudyIconName } from './StudyIcon';
import { Screen } from '../components/Screen';
import { useTheme } from '../theme/useTheme';
import { newCommandId } from '@/contracts/parse/turn-command';

export type StudyPage = '精通之路' | '知识库管理';
type Item = {
  lessons?: Lesson[];
  lastPoint?: string;
  material?: StudyDocument;
  id: string;
  name: string;
  files: string[];
};
type Store = {
  paths: Item[];
  folders: Item[];
  recent?: string;
  rootFiles?: string[];
  trash?: string[];
  listMode?: boolean;
};

export function StudyHub({
  config,
  page,
  close,
  start,
}: {
  config: ModelConfig;
  page: StudyPage;
  close: () => void;
  start: (
    text: string,
    doc?: StudyDocument,
    topic?: string,
    reference?: Citation,
  ) => void;
}) {
  const theme = useTheme();
  const [papers, change] = useState<Paper[]>([]);
  const [loaded, mark] = useState(false);
  const library = page === '知识库管理';
  const [store, setStore] = useState<Store>({ paths: [], folders: [] });
  const [ready, setReady] = useState(false);
  const [error, setError] = useState('');
  const [detail, showDetail] = useState<string>();
  const [editing, edit] = useState<Item>();
  const selectedPath = store.paths.find(x => x.id === detail);
  const [creating, setCreating] = useState(false);
  const [practice, setPractice] = useState(false);
  const lock = useRef(false);
  const items = store.paths;
  const ink = { color: theme.text };
  const card = [
    styles.card,
    { backgroundColor: theme.surface, borderColor: theme.border },
  ];

  useEffect(() => {
    if (page !== '知识库管理')
      loadPapers()
        .then(result => {
          change(result);
          mark(true);
        })
        .catch(() => setError('读取练习记录失败，请重新打开。'));
  }, [page]);

  useEffect(() => {
    AsyncStorage.getItem(storageKey)
      .then(raw => {
        if (raw) setStore(JSON.parse(raw));
        setReady(true);
      })
      .catch(() => setError('读取本机资料失败，请重新打开。'));
  }, []);

  function rating(id: string) {
    const stars = bananas(papers, id);
    return (
      <View
        accessible
        accessibilityLabel={stars === null ? '未测评' : stars + ' 个香蕉'}
        style={styles.rating}
      >
        {[1, 2, 3, 4, 5].map(i => (
          <StudyIcon
            key={i}
            name="banana"
            color={i <= (stars ?? 0) ? '#cb9217' : theme.muted}
          />
        ))}
      </View>
    );
  }
  async function save(next: Store) {
    await AsyncStorage.setItem(storageKey, JSON.stringify(next));
    setStore(next);
  }

  async function run(action: () => Promise<void>) {
    if (lock.current || !ready) return;
    lock.current = true;
    setError('');
    try {
      await action();
    } catch {
      setError('无法保存，请检查本机空间后重试。');
    } finally {
      lock.current = false;
    }
  }

  function back() {
    if (lock.current) return;
    setError('');
    if (creating) {
      setCreating(false);
      edit(undefined);
    } else if (detail) showDetail(undefined);
    else close();
  }
  function add(input: PlanInput, lessons?: Lesson[]) {
    const title = input.topic.trim();
    if (!title) return;
    if (items.some(item => item.id !== editing?.id && item.name === title)) {
      setError('名称已存在，请更换路径名称。');
      return;
    }
    run(async () => {
      const item: Item = {
        ...(editing ?? { id: newCommandId(), files: [] }),
        name: title,
        material: input.material,
        lessons,
      };
      await save({
        ...store,
        paths: editing
          ? items.map(x => (x.id === item.id ? item : x))
          : [item, ...items],
      });
      setCreating(false);
      edit(undefined);
      if (lessons) showDetail(item.id);
    });
  }
  function learn(item: Item, point: Point) {
    run(async () => {
      await save({
        ...store,
        recent: item.id,
        paths: items.map(x =>
          x.id === item.id ? { ...x, lastPoint: point.name } : x,
        ),
      });
      start(
        '请带我学习「' +
          item.name +
          '」中的「' +
          point.name +
          '」。学习目标：' +
          point.goal.replace(/[。！？.!?]+$/u, '') +
          '。请从直观例子开始，分步讲解。',
        item.material,
        point.name,
        sameDoc(item.material, point.reference?.doc)
          ? point.reference
          : undefined,
      );
    });
  }

  function link(id: string, material?: StudyDocument) {
    return run(() =>
      save({
        ...store,
        paths: items.map(item =>
          item.id === id ? { ...item, material } : item,
        ),
      }),
    );
  }
  function open(item: Item) {
    run(async () => {
      await save({ ...store, recent: item.id });
      start(
        '请带我学习「' + item.name + '」，从基础概念开始，结合例子讲解。',
        item.material,
        item.name,
      );
    });
  }

  if (practice)
    return (
      <Practice
        link={link}
        topics={items}
        config={config}
        papers={papers}
        close={() => setPractice(false)}
        rating={rating}
        update={p => change(old => [p, ...old.filter(x => x.id !== p.id)])}
      />
    );

  if (library)
    return (
      <Library
        config={config}
        store={store}
        save={save}
        close={close}
        ready={ready}
        error={error}
        report={setError}
        run={run}
      />
    );

  return (
    <Modal visible animationType="slide" onRequestClose={back}>
      <Screen>
        <View style={styles.header}>
          <Pressable
            accessibilityLabel="返回"
            accessibilityRole="button"
            onPress={back}
            style={styles.icon}
          >
            <StudyIcon name="back" />
          </Pressable>
          <Text
            numberOfLines={1}
            style={[styles.heading, styles.center, styles.fill, ink]}
          >
            {creating
              ? editing
                ? '生成知识点'
                : '新建学习路径'
              : selectedPath?.name ?? page}
          </Text>
          {!creating && !detail ? (
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="新建学习路径"
              style={styles.icon}
              disabled={!ready}
              onPress={() => setCreating(true)}
            >
              <StudyIcon name="plus" color={theme.primary} />
            </Pressable>
          ) : (
            <View style={styles.icon} />
          )}
        </View>
        <ScrollView
          key={creating ? 'create' : detail ?? 'list'}
          keyboardShouldPersistTaps="handled"
          contentContainerStyle={styles.body}
        >
          {error ? <Text style={{ color: theme.error }}>{error}</Text> : null}
          {creating ? (
            <PathPlanner
              config={config}
              initial={
                editing
                  ? { topic: editing.name, material: editing.material }
                  : undefined
              }
              save={add}
            />
          ) : selectedPath?.lessons ? (
            <Curriculum
              lessons={selectedPath.lessons}
              material={selectedPath.material}
              last={selectedPath.lastPoint}
              learn={point => learn(selectedPath, point)}
            />
          ) : (
            <>
              <Pressable
                accessibilityRole="button"
                style={[
                  styles.hero,
                  styles.row,
                  theme.dark ? styles.heroDark : styles.heroLight,
                ]}
                disabled={!ready || !loaded}
                onPress={() => setPractice(true)}
              >
                <View style={styles.fill}>
                  <Text style={[styles.heading, ink]}>练习</Text>
                  <Text style={{ color: theme.muted }}>检验你的学习成果</Text>
                </View>
                <StudyIcon name="practice" size={56} color={theme.primary} />
                <StudyIcon name="next" />
              </Pressable>
              <Text style={[styles.heading, ink]}>学习</Text>
              {items.map(item => (
                <View key={item.id} style={card}>
                  <Pressable
                    accessibilityRole="button"
                    onPress={() =>
                      item.lessons ? showDetail(item.id) : open(item)
                    }
                    style={styles.row}
                  >
                    <View style={styles.fill}>
                      <Text style={[styles.title, ink]}>{item.name}</Text>
                      {rating(item.id)}
                    </View>
                    {item.id === store.recent ? (
                      <Text style={{ color: theme.primary }}>上次选择</Text>
                    ) : (
                      <StudyIcon name="next" color={theme.muted} />
                    )}
                  </Pressable>
                  <MaterialLink
                    label={'关联资料 · ' + item.name}
                    value={item.material}
                    change={material => link(item.id, material)}
                  />
                  {!item.lessons && (
                    <Pressable
                      accessibilityRole="button"
                      accessibilityLabel={'AI 生成知识点 · ' + item.name}
                      onPress={() => {
                        setError('');
                        edit(item);
                        setCreating(true);
                      }}
                    >
                      <Text style={{ color: theme.primary }}>
                        AI 生成知识点
                      </Text>
                    </Pressable>
                  )}
                </View>
              ))}
              {!items.length && ready ? (
                <Pressable
                  accessibilityRole="button"
                  onPress={() => setCreating(true)}
                  style={[card, styles.import]}
                >
                  <StudyIcon name="plus" color={theme.primary} />
                  <Text style={[styles.title, ink]}>添加学习路径</Text>
                </Pressable>
              ) : null}
            </>
          )}
        </ScrollView>
      </Screen>
    </Modal>
  );
}

const styles = StyleSheet.create({
  heroDark: { backgroundColor: '#392a22' },
  heroLight: { backgroundColor: '#faead8' },
  fill: { flex: 1, gap: 8 },
  center: { textAlign: 'center' },
  header: {
    paddingHorizontal: 8,
    minHeight: 56,
    flexDirection: 'row',
    alignItems: 'center',
  },
  icon: {
    width: 44,
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  body: { padding: 16, gap: 14 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 14 },
  heading: { fontSize: 21, fontWeight: '700' },
  title: { fontSize: 17, fontWeight: '600' },
  hero: { borderRadius: 20, padding: 20, minHeight: 134 },
  card: { borderRadius: 16, borderWidth: 1, padding: 18, gap: 20 },
  rating: { flexDirection: 'row', gap: 6 },
  input: {
    paddingHorizontal: 18,
    minHeight: 46,
    borderRadius: 24,
    fontSize: 16,
  },
  import: {
    alignItems: 'center',
    borderStyle: 'dashed',
    gap: 10,
    paddingVertical: 28,
  },
});

type Entry = { id: string; name: string; parent: string; folder?: boolean };
function Library({
  config,
  store,
  save,
  close,
  ready,
  error,
  report,
  run,
}: {
  config: ModelConfig;
  store: Store;
  save: (s: Store) => Promise<void>;
  close: () => void;
  ready: boolean;
  error: string;
  report: (s: string) => void;
  run: (action: () => Promise<void>) => Promise<void>;
}) {
  const t = useTheme(),
    ink = { color: t.text },
    muted = { color: t.muted },
    surface = { backgroundColor: t.surface, borderColor: t.border };
  const [pdf, setPdf] = useState<Entry>();
  const [parent, enter] = useState('root'),
    [q, search] = useState(''),
    [menu, show] = useState<'add' | 'more' | null>(null),
    [name, rename] = useState(''),
    [creating, create] = useState(false),
    [bin, recycle] = useState(false),
    [selection, select] = useState<string[] | null>(null);
  const trash = store.trash ?? [],
    list = store.listMode;
  const folder = store.folders.find(f => f.id === parent);
  const folders: Entry[] = store.folders.map(f => ({
    id: f.id,
    parent: 'root',
    name: f.name,
    folder: true,
  }));
  const files = (names: string[], dir: string) =>
    names.map(n => ({ name: n, parent: dir, id: dir + '/' + n }));
  const all: Entry[] = [
    ...folders,
    ...files(store.rootFiles ?? [], 'root'),
    ...store.folders.flatMap(f => files(f.files, f.id)),
  ];
  const term = q.trim().toLowerCase();
  const entries = all.filter(
    e =>
      (bin
        ? trash.includes(e.id)
        : !trash.includes(e.id) &&
          !trash.includes(e.parent) &&
          (e.parent === parent || (!folder && term))) &&
      e.name.toLowerCase().includes(term),
  );
  function back() {
    if (menu) {
      show(null);
      return;
    }
    report('');
    if (creating) {
      create(false);
      rename('');
      return;
    }
    if (selection) {
      select(null);
      return;
    }
    search('');
    if (bin) recycle(false);
    else if (folder) enter('root');
    else close();
  }
  function addFolder() {
    const title = name.trim();
    if (!title) return;
    if (folders.some(f => f.name === title)) {
      report('已有同名文件夹，请检查资料空间和回收站。');
      return;
    }
    run(async () => {
      await save({
        ...store,
        folders: [
          { id: newCommandId(), name: title, files: [] },
          ...store.folders,
        ],
      });
      search('');
      back();
    });
  }
  function upload() {
    show(null);
    run(async () => {
      const result = await Picker.getDocumentAsync({
        type: [
          'application/pdf',
          'text/plain',
          'application/msword',
          'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        ],
        copyToCacheDirectory: true,
      });
      if (result.canceled) return;
      const asset = result.assets[0],
        filename = asset.name;
      if (
        !filename ||
        /[\\/]/.test(filename) ||
        filename === '.' ||
        filename === '..'
      ) {
        report('文件名无效，请重命名后导入。');
        return;
      }
      const names = folder?.files ?? store.rootFiles ?? [];
      if (names.includes(filename)) {
        report(
          trash.includes(parent + '/' + filename)
            ? '同名文件在回收站中，可直接恢复。'
            : '这里已有同名文件，未重复导入。',
        );
        return;
      }
      const directory = new Directory(Paths.document, 'study', parent);
      directory.create({ intermediates: true, idempotent: true });
      const file = new File(directory, filename);
      if (file.exists) {
        report('本机已有同名文件，未覆盖。');
        return;
      }
      new File(asset.uri).copy(file);
      const next = [filename, ...names];
      try {
        await save(
          folder
            ? {
                ...store,
                folders: store.folders.map(f =>
                  f.id === parent ? { ...f, files: next } : f,
                ),
              }
            : { ...store, rootFiles: next },
        );
      } catch (e) {
        file.delete();
        throw e;
      }
      search('');
    });
  }
  function move() {
    if (!selection?.length) return;
    const ids = selection;
    run(async () => {
      const restore = [
        ...ids,
        ...all.filter(e => ids.includes(e.id)).map(e => e.parent),
      ];
      await save({
        ...store,
        trash: bin
          ? trash.filter(id => !restore.includes(id))
          : [...trash, ...ids],
      });
      if (!bin) {
        for (const item of all) {
          if (
            !item.folder &&
            /\.pdf$/i.test(item.name) &&
            (ids.includes(item.id) || ids.includes(item.parent))
          ) {
            NativeModules.LocalPdf?.removeIndex?.(
              new File(Paths.document, 'study', item.parent, item.name).uri,
            );
          }
        }
      }
      select(null);
    });
  }
  function option(icon: StudyIconName, label: string, action: () => void) {
    return (
      <Pressable
        accessibilityRole="button"
        onPress={() => {
          show(null);
          action();
        }}
        style={lib.option}
      >
        <StudyIcon name={icon} />
        <Text style={[lib.label, ink]}>{label}</Text>
      </Pressable>
    );
  }
  function render({ item: e }: { item: Entry }) {
    const chosen = selection?.includes(e.id);
    const type = e.folder
      ? '文件夹'
      : /\.pdf$/i.test(e.name)
      ? 'PDF'
      : /\.docx?$/i.test(e.name)
      ? 'Word'
      : 'TXT';
    const color =
      type === 'PDF' ? '#ed4557' : type === 'Word' ? '#6898de' : t.primary;
    function toggle() {
      select(old =>
        old?.includes(e.id)
          ? old.filter(id => id !== e.id)
          : [...(old ?? []), e.id],
      );
    }
    function open() {
      if (selection || bin) {
        toggle();
        return;
      }
      if (e.folder) {
        enter(e.id);
        search('');
        report('');
        return;
      }
      if (/\.pdf$/i.test(e.name)) {
        setPdf(e);
        return;
      }
      const location =
        store.folders.find(f => f.id === e.parent)?.name ?? '资料空间';
      const file = new File(Paths.document, 'study', e.parent, e.name);
      Alert.alert(
        e.name,
        location +
          ' · ' +
          (file.exists
            ? Math.ceil(file.size / 1024) + ' KB · 仅保存在本机'
            : '未找到本地文件'),
      );
    }
    return (
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={e.name}
        accessibilityState={{ selected: !!chosen }}
        onLongPress={toggle}
        onPress={open}
        style={[
          lib.card,
          surface,
          list ? lib.line : lib.tile,
          chosen && { borderColor: t.primary, backgroundColor: t.secondary },
        ]}
      >
        <View
          style={[
            lib.preview,
            list ? lib.small : lib.large,
            { borderColor: t.border },
          ]}
        >
          <StudyIcon
            name={chosen ? 'check' : e.folder ? 'folder' : 'document'}
            color={chosen ? t.primary : color}
            size={30}
          />
          {!e.folder && !chosen && (
            <Text style={[lib.tag, { color }]}>{type}</Text>
          )}
        </View>
        <View style={lib.caption}>
          <Text numberOfLines={1} style={[lib.label, ink]}>
            {e.folder ? e.name : e.name.replace(/\.[^.]+$/, '')}
          </Text>
          <Text numberOfLines={1} style={muted}>
            {type}
          </Text>
        </View>
      </Pressable>
    );
  }
  if (pdf)
    return (
      <DocumentChat
        config={config}
        name={pdf.name}
        uri={new File(Paths.document, 'study', pdf.parent, pdf.name).uri}
        close={() => setPdf(undefined)}
      />
    );
  return (
    <Modal visible animationType="slide" onRequestClose={back}>
      <Screen>
        <View style={lib.bar}>
          <Pressable
            accessibilityLabel="返回"
            onPress={back}
            style={[lib.circle, { backgroundColor: t.secondary }]}
          >
            <StudyIcon name="back" />
          </Pressable>
          <Text numberOfLines={1} style={[lib.title, ink]}>
            {creating
              ? '新建文件夹'
              : selection
              ? '已选 ' + selection.length + ' 项'
              : bin
              ? '回收站'
              : folder?.name ?? '资料空间'}
          </Text>
          {!creating && !selection && (
            <View style={[lib.tools, { backgroundColor: t.secondary }]}>
              {!bin && (
                <Pressable
                  disabled={!ready}
                  accessibilityLabel="添加资料"
                  style={lib.circle}
                  onPress={() => {
                    Keyboard.dismiss();
                    show('add');
                  }}
                >
                  <StudyIcon name="plus" />
                </Pressable>
              )}
              <Pressable
                accessibilityLabel="更多操作"
                style={lib.circle}
                onPress={() => {
                  Keyboard.dismiss();
                  show('more');
                }}
              >
                <StudyIcon name="more" />
              </Pressable>
            </View>
          )}
        </View>
        {!!error && (
          <Text style={[lib.notice, { color: t.error }]}>{error}</Text>
        )}
        {creating ? (
          <View style={lib.form}>
            <TextInput
              accessibilityLabel="文件夹名称"
              autoFocus
              style={[styles.input, ink, surface]}
              value={name}
              onChangeText={rename}
              placeholderTextColor={t.muted}
              placeholder="文件夹名称"
              maxLength={80}
              onSubmitEditing={addFolder}
            />
            <Pressable
              disabled={!name.trim()}
              onPress={addFolder}
              style={[lib.circle, lib.wide, surface]}
            >
              <Text style={{ color: t.primary }}>创建</Text>
            </Pressable>
          </View>
        ) : (
          <>
            <FlatList
              key={list ? 'list' : 'grid'}
              data={entries}
              keyExtractor={e => e.id}
              numColumns={list ? 1 : 2}
              columnWrapperStyle={list ? undefined : lib.columns}
              contentContainerStyle={lib.content}
              renderItem={render}
              keyboardDismissMode="on-drag"
              ListEmptyComponent={
                <Text style={[lib.empty, muted]}>
                  {!ready
                    ? '正在读取资料…'
                    : term
                    ? '未找到匹配的名称'
                    : bin
                    ? '回收站为空'
                    : '点击右上角 ＋ 添加学习资料'}
                </Text>
              }
            />
            {selection ? (
              <Pressable
                disabled={!selection.length}
                style={[lib.bottom, surface]}
                onPress={move}
              >
                <Text style={{ color: selection.length ? t.primary : t.muted }}>
                  {bin ? '恢复所选项目' : '移入回收站'}
                </Text>
              </Pressable>
            ) : (
              <View style={[lib.bottom, surface]}>
                <StudyIcon name="search" />
                <TextInput
                  accessibilityLabel="搜索资料"
                  style={[lib.search, ink]}
                  placeholder={
                    bin
                      ? '搜索回收站'
                      : folder
                      ? '搜索当前文件夹'
                      : '资料空间内搜索'
                  }
                  placeholderTextColor={t.muted}
                  value={q}
                  onChangeText={search}
                />
              </View>
            )}
          </>
        )}
        {menu && (
          <View style={StyleSheet.absoluteFill}>
            <Pressable
              accessibilityLabel="关闭菜单"
              style={StyleSheet.absoluteFill}
              onPress={() => show(null)}
            />
            <View style={[lib.popup, surface]}>
              {menu === 'add' ? (
                <>
                  {option('upload', '导入文件', upload)}
                  {!folder &&
                    option('folder', '新建文件夹', () => {
                      report('');
                      create(true);
                    })}
                </>
              ) : (
                <>
                  {option(
                    list ? 'grid' : 'list',
                    list ? '以网格形式查看' : '以列表形式查看',
                    () => run(() => save({ ...store, listMode: !list })),
                  )}
                  {!!entries.length &&
                    option('check', '选择', () => select([]))}
                  {!bin &&
                    option('trash', '回收站', () => {
                      search('');
                      report('');
                      recycle(true);
                    })}
                </>
              )}
            </View>
          </View>
        )}
      </Screen>
    </Modal>
  );
}
const lib = StyleSheet.create({
  bar: {
    height: 68,
    marginHorizontal: 14,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  circle: {
    width: 44,
    height: 44,
    borderRadius: 24,
    alignItems: 'center',
    justifyContent: 'center',
  },
  title: {
    position: 'absolute',
    left: 89,
    right: 89,
    textAlign: 'center',
    fontWeight: '700',
    fontSize: 18,
  },
  tools: { borderRadius: 26, flexDirection: 'row' },
  popup: {
    position: 'absolute',
    top: 63,
    right: 15,
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: 23,
    elevation: 8,
    boxShadow: '0 5px 22px rgba(0,0,0,0.12)',
    padding: 10,
  },
  option: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 15,
    minHeight: 50,
    paddingHorizontal: 14,
  },
  notice: { marginHorizontal: 18, marginBottom: 8 },
  form: { padding: 18, gap: 14 },
  wide: { width: '100%' },
  content: { padding: 16, gap: 14 },
  columns: { justifyContent: 'space-between' },
  card: { borderWidth: 1, borderRadius: 22, overflow: 'hidden' },
  tile: { width: '48%' },
  line: { flexDirection: 'row', alignItems: 'center' },
  preview: { alignItems: 'center', justifyContent: 'center' },
  small: { width: 60 },
  large: { height: 100, borderBottomWidth: StyleSheet.hairlineWidth },
  caption: { flexShrink: 1, padding: 13, gap: 5 },
  label: { fontSize: 16, fontWeight: '600' },
  tag: { fontWeight: '700', fontSize: 11 },
  empty: { textAlign: 'center', marginTop: 70 },
  bottom: {
    marginHorizontal: 16,
    marginVertical: 10,
    borderWidth: 1,
    borderRadius: 28,
    minHeight: 52,
    paddingHorizontal: 16,
    flexDirection: 'row',
    justifyContent: 'center',
    alignItems: 'center',
    gap: 12,
  },
  search: { flex: 1, fontSize: 16, minHeight: 48 },
});
