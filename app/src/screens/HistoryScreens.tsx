import type { NativeStackScreenProps } from '@react-navigation/native-stack';
import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import type { ConversationDetail } from '../api/client';
import { ApiError, OfflineError } from '../api/client';
import { isEdited, type ConversationSummary } from '../domain/types';
import { t } from '../i18n/strings';
import type { RootStackParamList } from '../navigation/types';
import { useApp } from '../state/AppContext';
import { useAsync, type AsyncState } from '../state/useAsync';
import { FinalCaption, GapMarker, formatTime } from '../ui/captions';
import {
  Banner,
  Body,
  Button,
  ErrorState,
  Heading,
  Loading,
  Screen,
} from '../ui/components';

function StateBanner<T>({
  state,
  onRetry,
}: {
  state: AsyncState<T>;
  onRetry: () => void;
}) {
  switch (state.status) {
    case 'loading':
      return <Loading />;
    case 'offline':
      return <ErrorState message={t('common.offline')} onRetry={onRetry} />;
    case 'unauthenticated':
    case 'error':
      return <ErrorState message={t('common.error')} onRetry={onRetry} />;
    case 'ready':
      return null;
  }
}

export function historyRange(
  today: Date = new Date(),
  days = 30,
): { from: string; to: string } {
  const iso = (d: Date) => d.toISOString().slice(0, 10);
  const from = new Date(today.getTime() - days * 86400000);
  // One day of slack on both ends: local dates can differ from the UTC date.
  return {
    from: iso(new Date(from.getTime() - 86400000)),
    to: iso(new Date(today.getTime() + 86400000)),
  };
}

type HistoryProps = NativeStackScreenProps<RootStackParamList, 'History'>;

export function HistoryScreen({ navigation }: HistoryProps): React.JSX.Element {
  const { services, palette } = useApp();
  const [state, reload] = useAsync(() => {
    const { from, to } = historyRange();
    return services.api.history(from, to);
  }, [services.api]);

  const open = (c: ConversationSummary) =>
    navigation.navigate('ConversationDetail', {
      conversationId: c.id,
      title: c.title ?? undefined,
      timezone: c.timezone,
    });

  const row = (c: ConversationSummary) => (
    <Button
      key={c.id}
      kind="secondary"
      label={[
        c.title ?? t('history.untitled'),
        formatTime(c.started_at, c.timezone),
        c.message_count !== undefined
          ? t('history.messages', { count: c.message_count })
          : null,
      ]
        .filter(Boolean)
        .join(' \u00B7 ')}
      onPress={() => open(c)}
    />
  );

  return (
    <Screen testID="screen-history">
      <Heading>{t('history.title')}</Heading>
      <StateBanner state={state} onRetry={reload} />
      {state.status === 'ready' && state.data.length === 0 ? (
        <Body muted>{t('history.empty')}</Body>
      ) : null}
      {state.status === 'ready'
        ? state.data.map(day => (
            <View key={day.local_date} style={styles.day}>
              <Text
                accessibilityRole="header"
                style={[styles.date, { color: palette.text }]}
              >
                {day.local_date}
              </Text>
              {day.day_sessions.map(session => (
                <View key={session.id} style={styles.session}>
                  <Body muted>{t('history.day')}</Body>
                  {session.conversations.map(row)}
                </View>
              ))}
              {day.conversations.map(row)}
            </View>
          ))
        : null}
    </Screen>
  );
}

type DetailProps = NativeStackScreenProps<
  RootStackParamList,
  'ConversationDetail'
>;

export function ConversationDetailScreen({
  route,
}: DetailProps): React.JSX.Element {
  const { conversationId, title, timezone } = route.params;
  const { services } = useApp();
  const [state, reload] = useAsync(
    () => services.api.conversation(conversationId),
    [services.api, conversationId],
  );
  const [more, setMore] = useState<ConversationDetail['messages']>([]);
  const [cursor, setCursor] = useState<string | null | undefined>(undefined);
  const [moreError, setMoreError] = useState(false);

  const nextCursor =
    cursor === undefined && state.status === 'ready'
      ? state.data.next_cursor
      : cursor;
  const messages =
    state.status === 'ready' ? [...state.data.messages, ...more] : [];
  const gaps = state.status === 'ready' ? state.data.gaps : [];

  // Interleave gaps with messages by start time so gaps appear in position.
  type Entry =
    | { kind: 'message'; at: string; m: (typeof messages)[number] }
    | { kind: 'gap'; at: string; g: (typeof gaps)[number] };
  const entries: Entry[] = [
    ...messages.map(m => ({
      kind: 'message' as const,
      at: m.started_at ?? '',
      m,
    })),
    ...gaps.map(g => ({ kind: 'gap' as const, at: g.started_at, g })),
  ].sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0));

  const loadMore = async () => {
    if (!nextCursor) {
      return;
    }
    try {
      const page = await services.api.conversation(conversationId, nextCursor);
      setMore(current => [...current, ...page.messages]);
      setCursor(page.next_cursor);
      setMoreError(false);
    } catch (e) {
      setMoreError(e instanceof OfflineError || e instanceof ApiError);
    }
  };

  return (
    <Screen testID="screen-detail">
      <Heading>{title ?? t('detail.title')}</Heading>
      <StateBanner state={state} onRetry={reload} />
      {state.status === 'ready' && entries.length === 0 ? (
        <Body muted>{t('detail.empty')}</Body>
      ) : null}
      {entries.map(e =>
        e.kind === 'message' ? (
          <FinalCaption
            key={e.m.id}
            text={e.m.text}
            startedAt={e.m.started_at}
            timestampSource={e.m.timestamp_source}
            edited={isEdited(e.m)}
            timeZone={timezone}
          />
        ) : (
          <GapMarker
            key={e.g.id}
            gap={{
              reason: e.g.reason,
              startedAt: e.g.started_at,
              endedAt: e.g.ended_at,
            }}
            timeZone={timezone}
          />
        ),
      )}
      {moreError ? <Banner message={t('common.error')} /> : null}
      {nextCursor ? (
        <Button
          label={t('detail.loadMore')}
          kind="secondary"
          onPress={() => void loadMore()}
        />
      ) : null}
    </Screen>
  );
}

const styles = StyleSheet.create({
  day: { gap: 8 },
  session: { gap: 8, paddingLeft: 8 },
  date: { fontSize: 22, fontWeight: '700', lineHeight: 30 },
});
