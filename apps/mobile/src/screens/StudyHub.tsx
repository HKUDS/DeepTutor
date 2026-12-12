import AsyncStorage from '@react-native-async-storage/async-storage';
import * as Picker from 'expo-document-picker';
import { File, Paths, Directory } from 'expo-file-system';
import { useEffect, useState, useRef } from 'react';
import {
  Alert,
  FlatList,
  Keyboard,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { StudyIcon, type StudyIconName } from './StudyIcon';
import { Screen } from '../components/Screen';
import { useTheme } from '../theme/useTheme';
import { newCommandId } from '@/contracts/parse/turn-command';

type Item = { id: string; name: string; files: string[] };
type Store = {
  paths: Item[];
  folders: Item[];
  recent?: string;
  rootFiles?: string[];
};
const storageKey = 'deeptutor.local-study.v1';

export function StudyHub({ close }: { close: () => void }) {
  const [store, setStore] = useState<Store>({ paths: [], folders: [] });
  const [ready, setReady] = useState(false);
  const [error, setError] = useState('');
  const lock = useRef(false);
  useEffect(() => {
    AsyncStorage.getItem(storageKey)
      .then(raw => {
        if (raw) setStore(JSON.parse(raw));
        setReady(true);
      })
      .catch(() => setError('读取本机资料失败，请重新打开。'));
  }, []);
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
  return (
    <Library
      store={store}
      save={save}
      close={close}
      ready={ready}
      error={error}
      report={setError}
      run={run}
    />
  );
}

const styles = StyleSheet.create({
  input: {
    paddingHorizontal: 18,
    minHeight: 46,
    borderRadius: 24,
    fontSize: 16,
  },
});

type Entry = { id: string; name: string; parent: string; folder?: boolean };

function Library({
  store,
  save,
  close,
  ready,
  error,
  report,
  run,
}: {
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
  const [parent, enter] = useState('root'),
    [menu, show] = useState<'add' | null>(null),
    [name, rename] = useState(''),
    [creating, create] = useState(false);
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
  const entries = all.filter(e => e.parent === parent);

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
    if (folder) enter('root');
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
        report('这里已有同名文件，未重复导入。');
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
    const type = e.folder
      ? '文件夹'
      : /\.pdf$/i.test(e.name)
      ? 'PDF'
      : /\.docx?$/i.test(e.name)
      ? 'Word'
      : 'TXT';
    const color =
      type === 'PDF' ? '#ed4557' : type === 'Word' ? '#6898de' : t.primary;
    function open() {
      if (e.folder) {
        enter(e.id);
        report('');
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
        onPress={open}
        style={[lib.card, surface, lib.tile]}
      >
        <View style={[lib.preview, lib.large, { borderColor: t.border }]}>
          <StudyIcon
            name={e.folder ? 'folder' : 'document'}
            color={color}
            size={30}
          />
          {!e.folder && <Text style={[lib.tag, { color }]}>{type}</Text>}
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
            {creating ? '新建文件夹' : folder?.name ?? '资料空间'}
          </Text>
          {!creating && (
            <View style={[lib.tools, { backgroundColor: t.secondary }]}>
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
          <FlatList
            data={entries}
            keyExtractor={e => e.id}
            numColumns={2}
            columnWrapperStyle={lib.columns}
            contentContainerStyle={lib.content}
            renderItem={render}
            keyboardDismissMode="on-drag"
            ListEmptyComponent={
              <Text style={[lib.empty, muted]}>
                {!ready ? '正在读取资料…' : '点击右上角 ＋ 添加学习资料'}
              </Text>
            }
          />
        )}
        {menu && (
          <View style={StyleSheet.absoluteFill}>
            <Pressable
              accessibilityLabel="关闭菜单"
              style={StyleSheet.absoluteFill}
              onPress={() => show(null)}
            />
            <View style={[lib.popup, surface]}>
              {option('upload', '导入文件', upload)}
              {!folder &&
                option('folder', '新建文件夹', () => {
                  report('');
                  create(true);
                })}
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
