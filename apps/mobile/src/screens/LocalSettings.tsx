import { useEffect, useState, type ReactNode } from 'react';
import {
  AppState,
  BackHandler,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import * as SecureStore from 'expo-secure-store';
import { Action, ErrorNotice, Field } from '../components/FormControls';
import { FormScreen, LoadingScreen } from '../components/Screen';
import { useTheme } from '../theme/useTheme';
import { StudyIcon } from './StudyIcon';

const PIN = 'deeptutor.parent-pin.v1';
type Page = 'menu' | 'api' | 'parent';
export function LocalSettings({
  configured,
  close,
  openServer,
  children,
}: {
  configured: boolean;
  close: () => void;
  openServer?: () => void;
  children: ReactNode;
}) {
  const theme = useTheme();
  const [page, setPage] = useState<Page>(configured ? 'menu' : 'api');
  const [enabled, setEnabled] = useState<boolean>();
  const [unlocked, setUnlocked] = useState(false);
  const [pin, input] = useState('');
  const [repeat, confirm] = useState('');
  const [error, report] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    // First-run setup has nothing to protect. Reading the PIN here blocks that
    // screen when the keychain is slow or unavailable, so only an existing
    // configuration waits on SecureStore.
    if (!configured) {
      setEnabled(false);
      return;
    }
    let active = true;
    SecureStore.getItemAsync(PIN)
      .then(value => {
        if (active) setEnabled(value !== null);
      })
      .catch(() => {
        if (active) report('无法读取保护状态，请重试。');
      });
    return () => {
      active = false;
    };
  }, [attempt, configured]);
  function reset() {
    input('');
    confirm('');
    report(null);
    setUnlocked(false);
  }
  function back() {
    if (busy) return;
    reset();
    if (page === 'menu' || !configured) close();
    else setPage('menu');
  }
  useEffect(() => {
    const listener = BackHandler.addEventListener('hardwareBackPress', () => {
      if (!configured) return false;
      back();
      return true;
    });
    return () => listener.remove();
  });
  useEffect(() => {
    const sub = AppState.addEventListener('change', state => {
      if (state !== 'active' && enabled) {
        setUnlocked(false);
        input('');
        confirm('');
        if (configured) setPage('menu');
      }
    });
    return () => sub.remove();
  }, [enabled, configured]);
  if (!configured && !enabled) return <>{children}</>;
  if (enabled === undefined)
    return error ? (
      <FormScreen title="设置">
        <ErrorNotice message={error} />
        <Action
          title="重试"
          onPress={() => {
            report(null);
            setAttempt(n => n + 1);
          }}
        />
        {configured && <Action title="返回" onPress={close} />}
      </FormScreen>
    ) : (
      <LoadingScreen label="正在读取设置…" />
    );
  if (page === 'api' && (!enabled || unlocked)) return <>{children}</>;
  if (page === 'menu')
    return (
      <FormScreen title="设置">
        <View
          style={[
            styles.card,
            { backgroundColor: theme.surface, borderColor: theme.border },
          ]}
        >
          {(['api', 'parent'] as const).map(item => (
            <Pressable
              key={item}
              accessibilityRole="button"
              onPress={() => setPage(item)}
              style={styles.row}
            >
              <StudyIcon name={item === 'api' ? 'key' : 'shield'} />
              <Text style={[styles.title, { color: theme.text }]}>
                {item === 'api' ? 'API 配置' : '家长控制'}
              </Text>
              {item === 'parent' && (
                <Text style={{ color: theme.muted }}>
                  {enabled ? '已开启' : '未开启'}
                </Text>
              )}
              <StudyIcon name="next" color={theme.muted} size={17} />
            </Pressable>
          ))}
        </View>
        {openServer && (
          <Action title="DeepTutor · Server address" tone="secondary" onPress={openServer} />
        )}
        <Action title="返回" tone="secondary" onPress={close} />
      </FormScreen>
    );
  async function apply() {
    if (busy) return;
    if (!/^\d{6}$/.test(pin)) return report('请输入 6 位数字。');
    if (!enabled && pin !== repeat) return report('两次输入不一致。');
    setBusy(true);
    try {
      if (enabled) {
        if ((await SecureStore.getItemAsync(PIN)) !== pin) {
          input('');
          report('家长密码不正确。');
          return;
        }
        if (page === 'api') {
          input('');
          report(null);
          if (AppState.currentState !== 'background') setUnlocked(true);
          return;
        }
        await SecureStore.deleteItemAsync(PIN);
      } else await SecureStore.setItemAsync(PIN, pin);
      setEnabled(!enabled);
      reset();
      setPage('menu');
    } catch {
      report('无法访问本机安全存储，请重试。');
    } finally {
      setBusy(false);
    }
  }
  const field = {
    secureTextEntry: true,
    keyboardType: 'number-pad' as const,
    maxLength: 6,
    autoCorrect: false,
    editable: !busy,
  };
  return (
    <FormScreen
      title="家长控制"
      description={
        page === 'api'
          ? '请输入家长密码以访问 API 配置。'
          : '开启后，查看或修改 API 配置需要家长密码。仅在本机生效，不限制聊天内容和使用时长。请牢记密码，本机不支持找回。'
      }
    >
      <Field
        {...field}
        label={enabled ? '家长密码' : '设置 6 位数字密码'}
        value={pin}
        onChangeText={input}
      />
      {!enabled && (
        <Field
          {...field}
          label="确认密码"
          value={repeat}
          onChangeText={confirm}
        />
      )}
      <ErrorNotice message={error} />
      <Action
        disabled={busy}
        title={page === 'api' ? '解锁配置' : enabled ? '关闭保护' : '开启保护'}
        onPress={() => {
          apply();
        }}
      />
      {configured && <Action title="返回" tone="secondary" onPress={back} />}
    </FormScreen>
  );
}
const styles = StyleSheet.create({
  card: {
    borderRadius: 18,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 16,
  },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 60 },
  title: { flex: 1, fontSize: 16 },
});
