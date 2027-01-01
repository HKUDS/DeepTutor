import { StyleSheet, Text, View } from 'react-native';
import { Action, ErrorNotice } from '../components/FormControls';
import { FormScreen } from '../components/Screen';
import { radius, spacing, textSize, useTheme } from '../theme/useTheme';

export function SettingsScreen({
  origin,
  authenticated,
  busy = false,
  error,
  onDirect,
  onChangeServer,
  onOpenKnowledge,
  onSignOut,
}: {
  origin: string;
  authenticated: boolean;
  busy?: boolean;
  error?: string | null;
  onDirect?: () => void;
  onChangeServer: () => void;
  onOpenKnowledge: () => void;
  onSignOut: () => void;
}) {
  const theme = useTheme();

  return (
    <FormScreen topInset={false}>
      <View
        style={[
          styles.connection,
          { backgroundColor: theme.surface, borderColor: theme.border },
        ]}
      >
        <Text style={[styles.label, { color: theme.muted }]}>
          Current server
        </Text>
        <Text selectable style={[styles.address, { color: theme.text }]}>
          {origin}
        </Text>
      </View>
      <ErrorNotice message={error} />
      {authenticated ? (
        <Action
          title="Knowledge bases"
          onPress={onOpenKnowledge}
          tone="secondary"
          disabled={busy}
        />
      ) : null}
      <Action
        title="Change server"
        onPress={onChangeServer}
        tone="secondary"
        disabled={busy}
      />
      {authenticated ? (
        <Action
          title={busy ? 'Signing out…' : 'Sign out'}
          onPress={onSignOut}
          busy={busy}
        />
      ) : null}
      {onDirect && (
        <Action title="Direct chat" tone="secondary" onPress={onDirect} disabled={busy} />
      )}
    </FormScreen>
  );
}

const styles = StyleSheet.create({
  connection: {
    borderWidth: 1,
    borderRadius: radius.md,
    padding: spacing.lg,
    gap: spacing.xs,
  },
  label: { fontSize: textSize.small },
  address: { fontSize: textSize.body, fontWeight: '600' },
});
