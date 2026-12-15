import { MaterialLink, Reference } from './MaterialLink';
import type { StudyDocument, Citation } from '../services/studyDocument';
import { StudyIcon } from './StudyIcon';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  FlatList,
  Image,
  Keyboard,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
  type ListRenderItemInfo,
  type NativeScrollEvent,
  type NativeSyntheticEvent,
} from 'react-native';
import Svg, { Path } from 'react-native-svg';
import { ErrorNotice } from '../components/FormControls';
import { Screen } from '../components/Screen';
import { ChatExchangeRow } from '../features/chat/ChatExchangeRow';
import type { ChatExchange } from '../features/sessions/history';
import { spacing, useTheme } from '../theme/useTheme';

type DirectChatScreenProps = {
  material?: StudyDocument;
  onMaterial: (doc?: StudyDocument) => void;
  checking: boolean;
  title: string;
  initialDraft: string;
  messages: readonly ChatExchange[];
  running: boolean;
  error: string | null;
  onSend: (text: string) => boolean | Promise<boolean>;
  onStop: () => void;
  onNewChat: () => void;
  onOpenHistory: () => void;
  onOpenSettings: () => void;
};

const icons = {
  history: 'M4 6h16M4 12h16M4 18h10',
  newChat:
    'M12 20H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h9m-2 10 1-4 6-6 3 3-6 6-4 1z',
  settings: 'M4 7h16M4 17h16M8 4v6m8 4v6',
  send: 'M12 19V5m-6 6 6-6 6 6',
  stop: 'M7 7h10v10H7z',
};

function ChatIcon({
  icon,
  color,
}: {
  icon: keyof typeof icons;
  color: string;
}) {
  return (
    <Svg width={21} height={21} viewBox="0 0 24 24">
      <Path
        d={icons[icon]}
        fill="none"
        stroke={color}
        strokeWidth={1.8}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

function IconButton({
  icon,
  label,
  disabled,
  primary,
  onPress,
}: {
  icon: keyof typeof icons;
  label: string;
  disabled?: boolean;
  primary?: boolean;
  onPress: () => void;
}) {
  const theme = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [
        styles.iconButton,
        {
          backgroundColor: primary ? theme.primary : 'transparent',
          opacity: disabled ? 0.45 : pressed ? 0.7 : 1,
        },
      ]}
    >
      <ChatIcon icon={icon} color={primary ? theme.onPrimary : theme.text} />
    </Pressable>
  );
}

const minComposerHeight = 42;
const maxComposerHeight = 112;
const exchangeKey = (item: ChatExchange) => item.id;

export function DirectChatScreen({
  initialDraft,
  material,
  onMaterial,
  checking,
  title,
  messages,
  running,
  error,
  onSend,
  onStop,
  onNewChat,
  onOpenHistory,
  onOpenSettings,
}: DirectChatScreenProps) {
  const theme = useTheme();
  const [draft, setDraft] = useState(initialDraft);
  const input = useRef<TextInput>(null);
  const [draftHeight, setDraftHeight] = useState(minComposerHeight);
  const list = useRef<FlatList<ChatExchange>>(null);
  const activeId = running ? messages.at(-1)?.id : undefined;
  const follow = useRef(true);
  const gestureStartOffset = useRef(0);
  const scrollFrame = useRef<number | null>(null);
  const beginScroll = useCallback(
    (event: NativeSyntheticEvent<NativeScrollEvent>) => {
      gestureStartOffset.current = event.nativeEvent.contentOffset.y;
      follow.current = false;
    },
    [],
  );
  const followLatest = useCallback(() => {
    if (!follow.current || scrollFrame.current !== null) return;
    scrollFrame.current = requestAnimationFrame(() => {
      scrollFrame.current = null;
      if (follow.current) list.current?.scrollToEnd({ animated: false });
    });
  }, []);
  useEffect(
    () => () => {
      if (scrollFrame.current !== null)
        cancelAnimationFrame(scrollFrame.current);
      scrollFrame.current = null;
    },
    [],
  );

  const settleScroll = useCallback(
    (event: NativeSyntheticEvent<NativeScrollEvent>) => {
      const { contentOffset, contentSize, layoutMeasurement } =
        event.nativeEvent;
      const movedTowardLatest = contentOffset.y > gestureStartOffset.current;
      follow.current =
        movedTowardLatest &&
        contentSize.height - layoutMeasurement.height - contentOffset.y < 32;
    },
    [],
  );

  const renderExchange = useCallback(
    ({ item }: ListRenderItemInfo<ChatExchange>) => (
      <>
        <ChatExchangeRow item={item} active={item.id === activeId} />
        {(item as ChatExchange & { references?: Citation[] }).references?.map(
          (ref, i) => (
            <Reference key={i} source={ref} n={i + 1} />
          ),
        )}
      </>
    ),
    [activeId],
  );

  async function submit() {
    if (running || checking || !draft.trim()) return;
    const sent = onSend(draft.trim());
    if (!(typeof sent === 'boolean' ? sent : await sent)) return;
    follow.current = true;
    followLatest();
    setDraft('');
    setDraftHeight(minComposerHeight);
    Keyboard.dismiss();
  }

  return (
    <Screen>
      <View
        style={[
          styles.header,
          { backgroundColor: theme.background, borderColor: theme.border },
        ]}
      >
        <IconButton
          icon="history"
          label="历史会话"
          disabled={running || checking}
          onPress={() => {
            Keyboard.dismiss();
            onOpenHistory();
          }}
        />
        <Pressable
          disabled={running || checking}
          accessibilityRole="button"
          accessibilityLabel="模型设置"
          style={styles.titleButton}
          onPress={onOpenSettings}
        >
          <Text
            numberOfLines={1}
            style={[styles.headerTitle, { color: theme.text }]}
          >
            {title}
          </Text>
          <StudyIcon name="down" size={16} />
        </Pressable>
        <View style={styles.headerActions}>
          <IconButton
            icon="newChat"
            label="新建对话"
            disabled={running || checking}
            onPress={onNewChat}
          />
        </View>
      </View>
      <FlatList
        ref={list}
        data={messages}
        keyExtractor={exchangeKey}
        renderItem={renderExchange}
        contentContainerStyle={styles.conversation}
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="on-drag"
        onContentSizeChange={followLatest}
        onScrollBeginDrag={beginScroll}
        onScrollEndDrag={settleScroll}
        onMomentumScrollEnd={settleScroll}
        ListEmptyComponent={
          <View style={styles.empty}>
            <Image
              source={require('../../assets/study.png')}
              resizeMode="contain"
              style={styles.art}
            />
            <Text
              accessibilityRole="header"
              style={[styles.emptyTitle, { color: theme.text }]}
            >
              今天想学什么？
            </Text>
            <View style={styles.prompts}>
              {(
                [
                  ['讲懂一个概念', '请用通俗的语言讲解：', 'cap'],
                  ['帮我解题', '请逐步解答这道题：', 'chart'],
                  ['举个例子', '请举例说明：', 'bulb'],
                ] as const
              ).map(([label, prompt, icon]) => (
                <Pressable
                  key={label}
                  accessibilityRole="button"
                  style={[styles.prompt, { borderColor: theme.border }]}
                  onPress={() => {
                    setDraft(prompt + draft);
                    input.current?.focus();
                  }}
                >
                  <StudyIcon name={icon} color={theme.primary} size={18} />
                  <Text style={[styles.shortcutText, { color: theme.text }]}>
                    {label}
                  </Text>
                </Pressable>
              ))}
            </View>
          </View>
        }
      />
      <View
        style={[
          styles.composer,
          { backgroundColor: theme.background, borderColor: theme.border },
        ]}
      >
        <ErrorNotice message={error} />
        {material && (
          <MaterialLink
            label="切换聊天资料"
            disabled={running || checking}
            value={material}
            change={onMaterial}
          />
        )}
        {checking && (
          <Text style={{ color: theme.muted }}>正在查找本机资料…</Text>
        )}
        {running && !messages.at(-1)?.answer ? (
          <Text
            accessibilityLiveRegion="polite"
            style={[styles.status, { color: theme.muted }]}
          >
            模型正在回复…
          </Text>
        ) : null}
        <View
          style={[
            styles.inputShell,
            { borderColor: theme.border, backgroundColor: theme.background },
          ]}
        >
          {!material && (
            <MaterialLink
              compact
              disabled={running || checking}
              change={onMaterial}
              label="关联聊天资料"
            />
          )}
          <TextInput
            ref={input}
            accessibilityLabel="消息"
            placeholder={messages.length ? '继续追问…' : '输入你的问题'}
            placeholderTextColor={theme.muted}
            multiline
            editable={!running && !checking}
            value={draft}
            onChangeText={setDraft}
            onContentSizeChange={({ nativeEvent }) => {
              setDraftHeight(
                Math.min(
                  maxComposerHeight,
                  Math.max(minComposerHeight, nativeEvent.contentSize.height),
                ),
              );
            }}
            style={[
              styles.composerInput,
              {
                color: theme.text,
                height: draft ? draftHeight : minComposerHeight,
              },
            ]}
          />
          {running ? (
            <IconButton icon="stop" label="停止" primary onPress={onStop} />
          ) : (
            <IconButton
              icon="send"
              label="发送"
              primary
              disabled={checking || !draft.trim()}
              onPress={submit}
            />
          )}
        </View>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  shortcutText: { fontSize: 14 },
  header: {
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.xs,

    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.xs,
  },
  titleButton: {
    flex: 1,
    flexDirection: 'row',
    gap: 6,
    alignItems: 'center',
    justifyContent: 'center',
    minHeight: 44,
  },
  headerTitle: {
    flexShrink: 1,
    fontSize: 18,
    fontWeight: '700',
    textAlign: 'center',
  },
  headerActions: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.xs,
  },
  iconButton: {
    width: 44,
    height: 44,
    borderRadius: 24,
    alignItems: 'center',
    justifyContent: 'center',
  },
  status: { fontSize: 13, lineHeight: 19 },
  conversation: { flexGrow: 1, padding: spacing.lg, gap: spacing.lg },
  empty: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    padding: spacing.md,
  },
  art: { width: 235, maxWidth: '90%', height: 150 },
  prompts: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    justifyContent: 'center',
    gap: 10,
    marginTop: 26,
  },
  prompt: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 7,
    paddingHorizontal: 14,
    borderRadius: 24,
    borderWidth: 1,
    minHeight: 44,
  },
  emptyTitle: { fontSize: 28, fontWeight: '700' },
  composer: {
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.xs,
    gap: spacing.xs,
  },
  inputShell: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: spacing.xs,
    borderWidth: 1,
    borderRadius: 28,
    padding: spacing.xs,
  },
  composerInput: {
    flex: 1,
    minWidth: 0,
    paddingHorizontal: spacing.sm,
    paddingVertical: spacing.sm,
    fontSize: 16,
    lineHeight: 23,
    textAlignVertical: 'top',
  },
});
