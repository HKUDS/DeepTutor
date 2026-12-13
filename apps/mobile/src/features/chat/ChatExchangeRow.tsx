import { memo, useMemo } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import type { ChatExchange } from '../sessions/history';
import { ErrorNotice } from '../../components/FormControls';
import { radius, spacing, useTheme } from '../../theme/useTheme';
import { CopyText, MarkdownMessage } from './render/MarkdownMessage';
import { visibleAnswer } from './render/markdown';

export const ChatExchangeRow = memo(function ExchangeRow({
  item,
  active,
}: {
  item: ChatExchange;
  active: boolean;
}) {
  const theme = useTheme();
  const answer = useMemo(() => visibleAnswer(item.answer), [item.answer]);
  return (
    <View style={styles.exchange}>
      {item.question ? (
        <View style={styles.questionGroup}>
          <Text
            selectable
            style={[
              styles.question,
              { color: theme.text, backgroundColor: theme.secondary },
            ]}
          >
            {item.question}
          </Text>
          <CopyText value={item.question} label="复制提问" />
        </View>
      ) : null}
      {answer ? (
        <View style={styles.answer}>
          <Text
            style={[styles.brandLabel, { color: theme.primary }]}
          >
            DeepTutor
          </Text>
          <MarkdownMessage text={answer} streaming={active} />
          {!active ? <CopyText value={answer} label="复制回答" /> : null}
        </View>
      ) : null}
      {item.failed ? <ErrorNotice message={item.failed} /> : null}
    </View>
  );
});

const styles = StyleSheet.create({
  brandLabel: { fontWeight: '700', fontSize: 16 },
  exchange: { gap: spacing.xs },
  questionGroup: {
    alignSelf: 'flex-end',
    alignItems: 'flex-end',
    maxWidth: '86%',
  },
  question: {
    borderRadius: radius.lg,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm,
    fontSize: 15,
    lineHeight: 23,
  },
  answer: { gap: spacing.xs, paddingHorizontal: spacing.xs },
});
