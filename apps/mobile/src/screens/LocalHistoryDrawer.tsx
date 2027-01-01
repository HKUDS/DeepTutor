import type { StudyPage } from './StudyHub';
import { StudyIcon } from './StudyIcon';
import { useMemo, useRef, useState } from 'react';
import {
  ActivityIndicator,
  SectionList,
  Image,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
  type LayoutRectangle,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import {
  GestureDetector,
  GestureHandlerRootView,
  usePanGesture,
} from 'react-native-gesture-handler';
import Svg, { Path } from 'react-native-svg';
import { Action, ErrorNotice, Field } from '../components/FormControls';
import { Screen } from '../components/Screen';
import { radius, spacing, textSize, useTheme } from '../theme/useTheme';
import { groupSessions } from '../features/sessions/display';

export type LocalSessionSummary = {
  id: string;
  title: string;
  createdAt?: number;
  updatedAt?: number;
  pinned?: boolean;
};

type LocalHistoryDrawerProps = {
  sessions: readonly LocalSessionSummary[];
  currentSessionId: string | null;
  onClose: () => void;
  onOpen: (id: string) => void;
  onNewChat: () => void;
  navigate: (page: StudyPage | 'settings') => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
  onSetPinned: (id: string, pinned: boolean) => Promise<void>;
};

function titleOf(session: LocalSessionSummary) {
  return session.title || '未命名会话';
}

const menuWidth = 176;

const menuIcons = {
  pin: 'M16 3l5 5-4 2-3 3v4l-2 2-7-7 2-2h4l3-3 2-4zM8.5 15.5 3 21',
  rename: 'm14.5 5.5 4 4M4 20l1-5L16 4a2.8 2.8 0 0 1 4 4L9 19z',
  delete: 'M4 7h16m-10-3h4l1 3M6 7l1 13h10l1-13M10 10v6m4-6v6',
};

function SessionMenuItem({
  label,
  icon,
  disabled,
  busy,
  onPress,
}: {
  label: string;
  icon: keyof typeof menuIcons;
  disabled: boolean;
  busy?: boolean;
  onPress: () => void;
}) {
  const theme = useTheme();
  const color = icon === 'delete' ? theme.error : theme.text;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled, busy }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [
        styles.menuItem,
        { backgroundColor: pressed ? theme.secondary : 'transparent' },
      ]}
    >
      {busy ? (
        <ActivityIndicator size={22} color={color} />
      ) : (
        <Svg width={22} height={22} viewBox="0 0 24 24">
          <Path
            d={menuIcons[icon]}
            fill="none"
            stroke={color}
            strokeWidth={1.8}
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </Svg>
      )}
      <Text style={[styles.menuLabel, { color }]}>{label}</Text>
    </Pressable>
  );
}

export function LocalHistoryDrawer({
  sessions,
  currentSessionId,
  onClose,
  onOpen,
  onNewChat,
  navigate,
  onRename,
  onDelete,
  onSetPinned,
}: LocalHistoryDrawerProps) {
  const theme = useTheme();
  const insets = useSafeAreaInsets();
  const rowViews = useRef(new Map<string, View>());
  const overlay = useRef<View>(null);
  const [overlayFrame, setOverlayFrame] = useState<LayoutRectangle | null>(
    null,
  );
  const [menuHeight, setMenuHeight] = useState(0);
  const [dialog, setDialog] = useState<
    | {
        kind: 'actions';
        session: LocalSessionSummary;
        anchor: LayoutRectangle | null;
      }
    | { kind: 'rename' | 'delete'; session: LocalSessionSummary }
    | null
  >(null);
  const [draft, setDraft] = useState('');
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [searching, setSearching] = useState(false);
  const [search, setSearch] = useState('');
  const query = search.trim().toLowerCase();
  const sections = useMemo(
    () =>
      groupSessions(
        sessions.filter(session =>
          titleOf(session).toLowerCase().includes(query),
        ),
      ),
    [query, sessions],
  );
  const swipe = usePanGesture({
    activeOffsetX: -18,
    failOffsetY: [-12, 12],
    runOnJS: true,
    onDeactivate: event => {
      if (event.translationX < -45) onClose();
    },
  });

  function openActions(session: LocalSessionSummary) {
    setMenuHeight(0);
    const nextDialog = { kind: 'actions', session, anchor: null } as const;
    setDialog(nextDialog);
    const row = rowViews.current.get(session.id);
    row?.measureInWindow((x, y, width, height) => {
      if (width <= 0 || height <= 0) return;
      setDialog(current =>
        current === nextDialog
          ? { ...nextDialog, anchor: { x, y, width, height } }
          : current,
      );
    });
  }

  function closeDialog() {
    if (saving) return;
    setActionError(null);
    setDialog(null);
  }

  async function runAction(action: () => Promise<void>, errorMessage: string) {
    if (saving) return;
    setSaving(true);
    try {
      await action();
      setDialog(null);
    } catch {
      setActionError(errorMessage);
    } finally {
      setSaving(false);
    }
  }

  function saveRename() {
    const title = draft.trim();
    if (!dialog || !title) return;
    if (title === titleOf(dialog.session)) {
      closeDialog();
      return;
    }
    return runAction(
      () => onRename(dialog.session.id, title),
      '重命名会话失败，请重试。',
    );
  }

  const selected = dialog?.session;
  const menuOpen = dialog?.kind === 'actions';
  const anchor = menuOpen ? dialog.anchor : null;
  let menuPosition;
  if (anchor && overlayFrame) {
    const margin = spacing.sm;
    const width = Math.min(menuWidth, overlayFrame.width - 2 * margin);
    const rowTop = anchor.y - overlayFrame.y;
    const rowRight = anchor.x + anchor.width - overlayFrame.x;
    const below = rowTop + anchor.height + spacing.xs;
    const bottom = overlayFrame.height - insets.bottom - margin;
    const top =
      below + menuHeight <= bottom ? below : rowTop - menuHeight - spacing.xs;
    menuPosition = {
      position: 'absolute' as const,
      width,
      left: Math.max(
        margin,
        Math.min(rowRight - width / 2, overlayFrame.width - width - margin),
      ),
      top: Math.max(margin, Math.min(top, bottom - menuHeight)),
    };
  }

  return (
    <Modal transparent visible animationType="fade" onRequestClose={onClose}>
      <GestureHandlerRootView unstable_forceActive>
        <GestureDetector gesture={swipe}>
          <View style={styles.overlay}>
            <View
              style={[
                styles.drawer,
                {
                  backgroundColor: theme.background,
                  borderEndColor: theme.border,
                },
              ]}
            >
              <Screen>
                <View
                  style={[
                    styles.header,
                    {
                      backgroundColor: theme.background,
                      borderColor: theme.border,
                    },
                  ]}
                >
                  <View style={styles.heading}>
                    <Image
                      accessible
                      accessibilityLabel="DeepTutor"
                      accessibilityRole="header"
                      source={require('../../assets/deeptutor-wordmark.png')}
                      resizeMode="contain"
                      style={styles.wordmark}
                    />
                  </View>
                  <Pressable
                    accessibilityRole="button"
                    accessibilityLabel="搜索"
                    hitSlop={12}
                    onPress={() => {
                      setSearching(!searching);
                      setSearch('');
                    }}
                  >
                    <StudyIcon name="search" />
                  </Pressable>
                </View>
                {searching ? (
                  <View style={styles.searchRow}>
                    <TextInput
                      accessibilityLabel="搜索历史会话"
                      autoFocus
                      placeholder="搜索会话"
                      placeholderTextColor={theme.muted}
                      autoCorrect={false}
                      returnKeyType="search"
                      maxLength={200}
                      value={search}
                      onChangeText={setSearch}
                      style={[
                        styles.search,
                        !!search && styles.searchWithClear,
                        { color: theme.text, backgroundColor: theme.secondary },
                      ]}
                    />
                    {search ? (
                      <Pressable
                        accessibilityRole="button"
                        accessibilityLabel="清空搜索"
                        onPress={() => setSearch('')}
                        style={styles.clearSearch}
                      >
                        <Text style={{ color: theme.text }}>×</Text>
                      </Pressable>
                    ) : null}
                  </View>
                ) : (
                  <View style={[styles.links, { borderColor: theme.border }]}>
                    {(['新建对话', '精通之路', '知识库管理'] as const).map(
                      (label, index) => (
                        <Pressable
                          key={label}
                          style={styles.link}
                          accessibilityRole="button"
                          accessibilityLabel={
                            label === '新建对话' ? '新建' : label
                          }
                          onPress={() =>
                            label === '新建对话' ? onNewChat() : navigate(label)
                          }
                        >
                          <StudyIcon
                            name={(['edit', 'route', 'books'] as const)[index]}
                          />
                          <Text
                            style={[styles.linkText, { color: theme.text }]}
                          >
                            {label}
                          </Text>
                        </Pressable>
                      ),
                    )}
                  </View>
                )}
                <SectionList
                  sections={sections}
                  stickySectionHeadersEnabled={false}
                  keyboardShouldPersistTaps="handled"
                  keyboardDismissMode="on-drag"
                  keyExtractor={session => session.id}
                  contentContainerStyle={styles.list}
                  ListEmptyComponent={
                    <View style={styles.center}>
                      <Text style={[styles.emptyTitle, { color: theme.text }]}>
                        {query ? '没有找到相关会话' : '暂无历史会话'}
                      </Text>
                    </View>
                  }
                  renderSectionHeader={({ section }) => (
                    <Text
                      accessibilityRole="header"
                      style={[styles.sectionTitle, { color: theme.muted }]}
                    >
                      {section.title}
                    </Text>
                  )}
                  renderItem={({ item }) => {
                    const current = item.id === currentSessionId;
                    const title = titleOf(item);
                    return (
                      <Pressable
                        ref={node => {
                          if (node) rowViews.current.set(item.id, node);
                          else rowViews.current.delete(item.id);
                        }}
                        collapsable={false}
                        accessibilityRole="button"
                        accessibilityLabel={title}
                        accessibilityState={{ selected: current }}
                        accessibilityActions={[
                          { name: 'longpress', label: '会话操作' },
                        ]}
                        onAccessibilityAction={({ nativeEvent }) => {
                          if (nativeEvent.actionName === 'longpress') {
                            openActions(item);
                          }
                        }}
                        onPress={() => onOpen(item.id)}
                        onLongPress={() => openActions(item)}
                        style={({ pressed }) => [
                          styles.row,
                          {
                            backgroundColor:
                              current || pressed
                                ? theme.secondary
                                : 'transparent',
                          },
                        ]}
                      >
                        <Text
                          numberOfLines={1}
                          style={[
                            styles.entryLabel,
                            { color: current ? theme.primary : theme.text },
                          ]}
                        >
                          {title}
                        </Text>
                      </Pressable>
                    );
                  }}
                />

                <Pressable
                  style={[
                    styles.link,
                    styles.bottomBar,
                    { borderColor: theme.border },
                  ]}
                  accessibilityRole="button"
                  onPress={() => navigate('settings')}
                >
                  <StudyIcon name="settings" />
                  <Text style={[styles.linkText, { color: theme.text }]}>
                    设置
                  </Text>
                </Pressable>
                <Modal
                  visible={dialog !== null}
                  transparent
                  animationType="fade"
                  onRequestClose={closeDialog}
                >
                  <View
                    ref={overlay}
                    collapsable={false}
                    onLayout={() =>
                      overlay.current?.measureInWindow(
                        (x, y, width, height) => {
                          if (width > 0 && height > 0)
                            setOverlayFrame({ x, y, width, height });
                        },
                      )
                    }
                    style={[styles.backdrop, menuOpen && styles.menuBackdrop]}
                  >
                    {menuOpen ? (
                      <Pressable
                        accessible={false}
                        testID="session-menu-backdrop"
                        disabled={saving}
                        onPress={closeDialog}
                        style={StyleSheet.absoluteFill}
                      />
                    ) : null}
                    <View
                      accessibilityViewIsModal
                      onAccessibilityEscape={closeDialog}
                      onLayout={
                        menuOpen
                          ? event =>
                              setMenuHeight(event.nativeEvent.layout.height)
                          : undefined
                      }
                      style={[
                        styles.dialog,
                        menuOpen && styles.menuDialog,
                        menuPosition,
                        anchor &&
                          (!menuPosition || !menuHeight) &&
                          styles.measuringMenu,
                        {
                          backgroundColor: theme.background,
                          borderColor: theme.border,
                        },
                      ]}
                    >
                      {dialog && !menuOpen ? (
                        <Text
                          accessibilityRole="header"
                          style={[styles.emptyTitle, { color: theme.text }]}
                        >
                          {dialog.kind === 'rename'
                            ? '重命名会话'
                            : '删除此会话？'}
                        </Text>
                      ) : null}
                      {menuOpen && selected ? (
                        <View>
                          <SessionMenuItem
                            icon="pin"
                            label={selected.pinned ? '取消置顶' : '置顶'}
                            disabled={saving}
                            busy={saving}
                            onPress={() =>
                              runAction(
                                () =>
                                  onSetPinned(selected.id, !selected.pinned),
                                selected.pinned
                                  ? '取消置顶失败，请重试。'
                                  : '置顶失败，请重试。',
                              )
                            }
                          />
                          <SessionMenuItem
                            icon="rename"
                            label="重命名"
                            disabled={saving}
                            onPress={() => {
                              setActionError(null);
                              setDraft(titleOf(selected));
                              setDialog({ kind: 'rename', session: selected });
                            }}
                          />
                          <SessionMenuItem
                            icon="delete"
                            label="删除"
                            disabled={saving}
                            onPress={() => {
                              setActionError(null);
                              setDialog({ kind: 'delete', session: selected });
                            }}
                          />
                        </View>
                      ) : null}
                      {dialog?.kind === 'rename' ? (
                        <Field
                          label="标题"
                          value={draft}
                          onChangeText={setDraft}
                          autoFocus
                          editable={!saving}
                          maxLength={200}
                          returnKeyType="done"
                          onSubmitEditing={saveRename}
                        />
                      ) : null}
                      {dialog?.kind === 'delete' && selected ? (
                        <Text style={[styles.hint, { color: theme.muted }]}>
                          {`手机上的「${titleOf(
                            selected,
                          )}」及其中的消息将被删除。`}
                        </Text>
                      ) : null}
                      <ErrorNotice message={actionError} />
                      {dialog && !menuOpen ? (
                        <View style={styles.dialogActions}>
                          <Action
                            title="取消"
                            tone="secondary"
                            disabled={saving}
                            onPress={closeDialog}
                          />
                          {dialog?.kind === 'rename' ? (
                            <Action
                              title="保存"
                              disabled={!draft.trim()}
                              busy={saving}
                              onPress={saveRename}
                            />
                          ) : null}
                          {dialog?.kind === 'delete' && selected ? (
                            <Action
                              title="确认删除"
                              busy={saving}
                              onPress={() =>
                                runAction(
                                  () => onDelete(selected.id),
                                  '删除会话失败，请重试。',
                                )
                              }
                            />
                          ) : null}
                        </View>
                      ) : null}
                    </View>
                  </View>
                </Modal>
              </Screen>
            </View>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="收起历史会话"
              onPress={onClose}
              style={styles.scrim}
            />
          </View>
        </GestureDetector>
      </GestureHandlerRootView>
    </Modal>
  );
}

const styles = StyleSheet.create({
  linkText: { fontSize: 16 },
  overlay: { flex: 1, flexDirection: 'row' },
  drawer: {
    width: '80%',
    maxWidth: 420,
    borderEndWidth: StyleSheet.hairlineWidth,
  },
  scrim: { flex: 1, backgroundColor: 'rgba(0,0,0,0.24)' },
  searchRow: {
    marginHorizontal: spacing.lg,
    marginTop: spacing.sm,
    justifyContent: 'center',
  },
  search: {
    minHeight: 44,
    paddingStart: spacing.md,
    paddingEnd: spacing.md,
    paddingVertical: spacing.sm,
    borderRadius: radius.md,
    fontSize: textSize.small,
  },
  searchWithClear: { paddingEnd: 44 },
  clearSearch: {
    height: 44,
    width: 44,
    position: 'absolute',
    end: 0,
    alignItems: 'center',
    justifyContent: 'center',
  },
  sectionTitle: {
    paddingHorizontal: spacing.xs,
    paddingTop: spacing.sm,
    fontSize: 12,
    fontWeight: '700',
  },
  header: {
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.sm,
    borderBottomWidth: StyleSheet.hairlineWidth,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: spacing.md,
  },
  heading: { flex: 1, gap: spacing.xs },
  wordmark: { width: '100%', maxWidth: 136, height: 38 },
  entryLabel: { fontSize: textSize.small, fontWeight: '600' },
  hint: { fontSize: textSize.small, lineHeight: 20 },
  list: {
    flexGrow: 1,
    paddingHorizontal: spacing.lg,
    paddingTop: spacing.sm,
    paddingBottom: spacing.lg,
  },
  center: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    padding: spacing.xl,
    gap: spacing.sm,
  },
  emptyTitle: { fontSize: textSize.body, fontWeight: '700' },
  row: {
    minHeight: 44,
    justifyContent: 'center',
    borderRadius: radius.sm,
    paddingHorizontal: spacing.xs,
    paddingVertical: spacing.xs,
  },
  links: {
    marginHorizontal: 16,
    paddingBottom: 8,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  link: { flexDirection: 'row', alignItems: 'center', gap: 16, minHeight: 44 },
  bottomBar: {
    marginHorizontal: 16,
    minHeight: 58,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  backdrop: {
    flex: 1,
    backgroundColor: 'rgba(0,0,0,0.4)',
    justifyContent: 'center',
    padding: spacing.xl,
  },
  menuBackdrop: { backgroundColor: 'rgba(0,0,0,0.16)' },
  dialog: {
    borderRadius: radius.lg,
    borderWidth: StyleSheet.hairlineWidth,
    padding: spacing.lg,
    gap: spacing.md,
  },
  dialogActions: {
    flexDirection: 'row',
    justifyContent: 'flex-end',
    gap: spacing.sm,
  },
  menuDialog: {
    width: '100%',
    maxWidth: menuWidth,
    alignSelf: 'center',
    paddingHorizontal: spacing.sm,
    paddingVertical: spacing.xs,
  },
  measuringMenu: { opacity: 0 },
  menuItem: {
    minHeight: 44,
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.md,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.xs,
  },
  menuLabel: { fontSize: textSize.body, fontWeight: '600', flexShrink: 1 },
});
