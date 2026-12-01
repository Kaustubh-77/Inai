import type { NativeStackScreenProps } from '@react-navigation/native-stack';
import React, { useCallback, useEffect, useState } from 'react';
import { FlatList, StyleSheet, Text, View } from 'react-native';

import type { ConversationDetail } from '../api/client';
import { ApiError, OfflineError } from '../api/client';
import {
  isEdited,
  type ConversationSummary,
  type DayGroup,
} from '../domain/types';
import { t } from '../i18n/strings';
import type { RootStackParamList } from '../navigation/types';
import type {
  LocalConversation,
  LocalMessage,
  LocalStore,
  PendingOp,
  SearchHit,
} from '../store/LocalStore';
import type { SyncEngine, SyncOutcome } from '../sync/SyncEngine';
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
  TextField,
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

/**
 * Reads from the local store, re-reading after every sync. Keeps the previous data while it
 * re-reads, so edits do not flash a loading state.
 */
function useStoreQuery<T>(
  store: LocalStore,
  sync: SyncEngine,
  load: (store: LocalStore) => Promise<T>,
  deps: ReadonlyArray<unknown>,
): {
  data: { value: T } | null;
  reload: () => Promise<void>;
  lastSync: SyncOutcome | null;
} {
  const [data, setData] = useState<{ value: T } | null>(null);
  const [lastSync, setLastSync] = useState<SyncOutcome | null>(null);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const stableLoad = useCallback(() => load(store), [store, ...deps]);
  const reload = useCallback(async () => {
    setData({ value: await stableLoad() });
  }, [stableLoad]);
  useEffect(() => {
    let active = true;
    stableLoad().then(value => active && setData({ value }));
    const off = sync.subscribe(outcome => {
      setLastSync(outcome);
      stableLoad().then(value => active && setData({ value }));
    });
    return () => {
      active = false;
      off();
    };
  }, [stableLoad, sync]);
  return { data, reload, lastSync };
}

function SyncBanner({ outcome }: { outcome: SyncOutcome | null }) {
  if (!outcome || outcome.status === 'stopped') {
    return null;
  }
  if (outcome.status === 'offline') {
    return <Banner message={t('history.syncOffline')} testID="sync-offline" />;
  }
  if (outcome.status === 'synced') {
    return outcome.conflicts > 0 ? (
      <Banner message={t('history.conflicts')} testID="sync-conflicts" />
    ) : null;
  }
  return <Banner message={t('history.syncFailed')} testID="sync-failed" />;
}

/** The store is about to open for the signed-in user: wait instead of going online. */
function useStoreOpening(): boolean {
  const { local, auth, services } = useApp();
  return (
    local.status === 'opening' ||
    (local.status === 'closed' &&
      auth.status === 'signed_in' &&
      services.localData !== null)
  );
}

type HistoryProps = NativeStackScreenProps<RootStackParamList, 'History'>;
type Open = (c: Pick<ConversationSummary, 'id' | 'title' | 'timezone'>) => void;

function ConversationRow({
  c,
  open,
}: {
  c: ConversationSummary;
  open: Open;
}): React.JSX.Element {
  return (
    <Button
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
}

function DayList({ days, open }: { days: DayGroup[]; open: Open }) {
  const { palette } = useApp();
  if (days.length === 0) {
    return <Body muted>{t('history.empty')}</Body>;
  }
  return (
    <>
      {days.map(day => (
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
              {session.conversations.map(c => (
                <ConversationRow key={c.id} c={c} open={open} />
              ))}
            </View>
          ))}
          {day.conversations.map(c => (
            <ConversationRow key={c.id} c={c} open={open} />
          ))}
        </View>
      ))}
    </>
  );
}

function LocalHistory({
  store,
  sync,
  wasReset,
  open,
}: {
  store: LocalStore;
  sync: SyncEngine;
  wasReset: boolean;
  open: Open;
}) {
  const { data, lastSync } = useStoreQuery(store, sync, s => s.history(), []);
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<SearchHit[] | null>(null);

  useEffect(() => {
    void sync.sync();
  }, [sync]);

  useEffect(() => {
    let active = true;
    if (!query.trim()) {
      setHits(null);
      return;
    }
    store.search(query).then(result => active && setHits(result));
    return () => {
      active = false;
    };
  }, [store, query]);

  return (
    <>
      {wasReset ? <Banner message={t('history.storeReset')} /> : null}
      <SyncBanner outcome={lastSync} />
      <TextField
        label={t('history.search')}
        value={query}
        onChangeText={setQuery}
        testID="history-search"
      />
      {hits ? (
        <View style={styles.day} testID="search-results">
          <Body muted>
            {hits.length === 0
              ? t('history.noResults')
              : t('history.searchResults', { count: hits.length })}
          </Body>
          {hits.map(h => (
            <Button
              key={h.messageId}
              kind="secondary"
              label={`${h.localDate} \u00B7 ${
                h.title ?? t('history.untitled')
              }: ${h.text}`}
              onPress={() =>
                open({
                  id: h.conversationId,
                  title: h.title,
                  timezone: h.timezone,
                })
              }
            />
          ))}
        </View>
      ) : data === null ? (
        <Loading />
      ) : (
        <DayList days={data.value} open={open} />
      )}
      <Button
        label={t('history.refresh')}
        kind="secondary"
        onPress={() => void sync.sync()}
        testID="history-refresh"
      />
    </>
  );
}

function OnlineHistory({ open }: { open: Open }) {
  const { services } = useApp();
  const [state, reload] = useAsync(() => {
    const { from, to } = historyRange();
    return services.api.history(from, to);
  }, [services.api]);
  return (
    <>
      <StateBanner state={state} onRetry={reload} />
      {state.status === 'ready' ? (
        <DayList days={state.data} open={open} />
      ) : null}
    </>
  );
}

export function HistoryScreen({ navigation }: HistoryProps): React.JSX.Element {
  const { local } = useApp();
  const opening = useStoreOpening();
  const open: Open = c =>
    navigation.navigate('ConversationDetail', {
      conversationId: c.id,
      title: c.title ?? undefined,
      timezone: c.timezone,
    });

  return (
    <Screen testID="screen-history">
      <Heading>{t('history.title')}</Heading>
      {local.status === 'ready' ? (
        <LocalHistory
          store={local.store}
          sync={local.sync}
          wasReset={local.wasReset}
          open={open}
        />
      ) : opening ? (
        <Loading />
      ) : (
        <>
          {local.status === 'unavailable' ? (
            <Banner
              message={t('history.storeUnavailable')}
              testID="store-unavailable"
            />
          ) : null}
          <OnlineHistory open={open} />
        </>
      )}
    </Screen>
  );
}

// --- conversation detail ----------------------------------------------------------------------

type DetailProps = NativeStackScreenProps<
  RootStackParamList,
  'ConversationDetail'
>;

function ConflictPanel({
  op,
  mine,
  rename = false,
  onResolve,
}: {
  op: PendingOp;
  mine: string;
  rename?: boolean;
  onResolve: (choice: 'keep_mine' | 'use_server') => void;
}) {
  const theirs = op.conflict?.serverValue ?? t('detail.originalOnly');
  return (
    <View style={styles.panel} testID="conflict-panel">
      <Banner
        message={
          op.state === 'rejected'
            ? t('detail.rejected')
            : rename
            ? t('detail.conflictTitleRename')
            : t('detail.conflictTitle')
        }
        tone="danger"
      />
      <Body>{t('detail.conflictMine', { text: mine })}</Body>
      {op.state === 'conflict' ? (
        <Body>{t('detail.conflictTheirs', { text: theirs })}</Body>
      ) : null}
      {op.state === 'conflict' ? (
        <Button
          label={t('detail.keepMine')}
          onPress={() => onResolve('keep_mine')}
          testID="conflict-keep-mine"
        />
      ) : null}
      <Button
        label={t('detail.useTheirs')}
        kind="secondary"
        onPress={() => onResolve('use_server')}
        testID="conflict-use-theirs"
      />
    </View>
  );
}

function MessageItem({
  m,
  timezone,
  store,
  after,
}: {
  m: LocalMessage;
  timezone?: string;
  store: LocalStore;
  after: () => Promise<void>;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const act = async (fn: () => Promise<void>) => {
    await fn();
    await after();
  };
  // Screen readers hear which message an action belongs to, not just "Edit" repeatedly.
  const about = (action: string) =>
    t('detail.actionFor', { action, text: snippet(m.text) });
  return (
    <View style={styles.message} testID={`message-${m.id}`}>
      <FinalCaption
        text={m.text}
        startedAt={m.startedAt}
        timestampSource={m.timestampSource}
        edited={m.edited}
        timeZone={timezone}
      />
      {m.edited ? (
        <Body muted>{t('detail.original', { text: m.originalText })}</Body>
      ) : null}
      {m.bookmarked ? (
        <Body muted>{`\u2605 ${t('detail.bookmarked')}`}</Body>
      ) : null}
      {m.pending ? <Body muted>{t('detail.notSynced')}</Body> : null}
      {m.conflict ? (
        <ConflictPanel
          op={m.conflict}
          mine={m.conflict.value ?? t('detail.originalOnly')}
          onResolve={choice =>
            void act(() => store.resolveConflict(m.conflict!.id, choice))
          }
        />
      ) : draft !== null ? (
        <View style={styles.panel}>
          <TextField
            label={t('detail.editLabel')}
            value={draft}
            onChangeText={setDraft}
            multiline
            testID={`edit-input-${m.id}`}
          />
          <View style={styles.row}>
            <Button
              label={t('detail.save')}
              onPress={() =>
                void act(async () => {
                  // Saving the original text unchanged means "no correction".
                  await store.editMessage(
                    m.id,
                    draft === m.originalText ? null : draft,
                  );
                  setDraft(null);
                })
              }
              testID={`edit-save-${m.id}`}
            />
            <Button
              label={t('common.cancel')}
              kind="secondary"
              onPress={() => setDraft(null)}
            />
          </View>
        </View>
      ) : (
        <View style={styles.row}>
          <Button
            label={t('detail.edit')}
            a11yLabel={about(t('detail.edit'))}
            kind="secondary"
            onPress={() => setDraft(m.text)}
            testID={`edit-${m.id}`}
          />
          {m.edited ? (
            <Button
              label={t('detail.revert')}
              a11yLabel={about(t('detail.revert'))}
              kind="secondary"
              onPress={() => void act(() => store.editMessage(m.id, null))}
              testID={`revert-${m.id}`}
            />
          ) : null}
          <Button
            label={m.bookmarked ? t('detail.unbookmark') : t('detail.bookmark')}
            a11yLabel={about(
              m.bookmarked ? t('detail.unbookmark') : t('detail.bookmark'),
            )}
            kind="secondary"
            onPress={() =>
              void act(() => store.setBookmark(m.id, !m.bookmarked))
            }
            testID={`bookmark-${m.id}`}
          />
        </View>
      )}
    </View>
  );
}

/** First words of a message, for screen-reader labels of its actions. */
function snippet(text: string): string {
  const words = text.trim().split(/\s+/).slice(0, 6).join(' ');
  return words.length < text.trim().length ? `${words}\u2026` : words;
}

type Entry =
  | { kind: 'message'; at: string; m: LocalMessage }
  | { kind: 'gap'; at: string; g: LocalConversation['gaps'][number] };

function LocalDetail({
  conversationId,
  timezone,
  store,
  sync,
}: {
  conversationId: string;
  timezone?: string;
  store: LocalStore;
  sync: SyncEngine;
}) {
  const { data: result, reload } = useStoreQuery(
    store,
    sync,
    s => s.conversation(conversationId),
    [conversationId],
  );
  const [titleDraft, setTitleDraft] = useState<string | null>(null);
  useEffect(() => {
    // A conversation recorded moments ago may not be on this device yet.
    void sync.sync();
  }, [sync]);
  const after = async () => {
    await reload();
    void sync.sync(); // pushes now if online; stays queued otherwise
  };

  if (result === null) {
    return <Loading />;
  }
  const data = result.value;
  if (data === null) {
    return <Body muted>{t('detail.empty')}</Body>;
  }
  const entries: Entry[] = [
    ...data.messages.map(m => ({
      kind: 'message' as const,
      at: m.startedAt ?? '',
      m,
    })),
    ...data.gaps.map(g => ({ kind: 'gap' as const, at: g.started_at, g })),
  ].sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0));

  const header = (
    <View style={styles.listHeader}>
      <Heading>{data.title ?? t('detail.title')}</Heading>
      {data.titlePending ? <Body muted>{t('detail.notSynced')}</Body> : null}
      {data.titleConflict ? (
        <ConflictPanel
          op={data.titleConflict}
          mine={data.titleConflict.value ?? t('history.untitled')}
          rename
          onResolve={choice =>
            void store
              .resolveConflict(data.titleConflict!.id, choice)
              .then(after)
          }
        />
      ) : titleDraft !== null ? (
        <View style={styles.panel}>
          <TextField
            label={t('detail.renameLabel')}
            value={titleDraft}
            onChangeText={setTitleDraft}
            testID="rename-input"
          />
          <View style={styles.row}>
            <Button
              label={t('detail.save')}
              onPress={() =>
                void store
                  .renameConversation(conversationId, titleDraft)
                  .then(() => setTitleDraft(null))
                  .then(after)
              }
              testID="rename-save"
            />
            <Button
              label={t('common.cancel')}
              kind="secondary"
              onPress={() => setTitleDraft(null)}
            />
          </View>
        </View>
      ) : (
        <Button
          label={t('detail.rename')}
          kind="secondary"
          onPress={() => setTitleDraft(data.title ?? '')}
          testID="rename"
        />
      )}
    </View>
  );

  // Virtualised: a full-day transcript can hold thousands of messages.
  return (
    <FlatList
      style={styles.fill}
      contentContainerStyle={styles.list}
      keyboardShouldPersistTaps="handled"
      data={entries}
      keyExtractor={e => (e.kind === 'message' ? e.m.id : e.g.id)}
      ListHeaderComponent={header}
      ListEmptyComponent={<Body muted>{t('detail.empty')}</Body>}
      renderItem={({ item: e }) =>
        e.kind === 'message' ? (
          <MessageItem
            m={e.m}
            timezone={timezone ?? data.summary.timezone}
            store={store}
            after={after}
          />
        ) : (
          <GapMarker
            gap={{
              reason: e.g.reason,
              startedAt: e.g.started_at,
              endedAt: e.g.ended_at,
            }}
            timeZone={timezone ?? data.summary.timezone}
          />
        )
      }
      testID="detail-list"
    />
  );
}

function OnlineDetail({
  conversationId,
  title,
  timezone,
}: {
  conversationId: string;
  title?: string;
  timezone?: string;
}) {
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

  type OnlineEntry =
    | { kind: 'message'; at: string; m: (typeof messages)[number] }
    | { kind: 'gap'; at: string; g: (typeof gaps)[number] };
  const entries: OnlineEntry[] = [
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
    <FlatList
      style={styles.fill}
      contentContainerStyle={styles.list}
      data={entries}
      keyExtractor={e => (e.kind === 'message' ? e.m.id : e.g.id)}
      ListHeaderComponent={
        <View style={styles.listHeader}>
          <Heading>{title ?? t('detail.title')}</Heading>
          <Body muted>{t('detail.readOnly')}</Body>
          <StateBanner state={state} onRetry={reload} />
        </View>
      }
      ListEmptyComponent={
        state.status === 'ready' ? (
          <Body muted>{t('detail.empty')}</Body>
        ) : undefined
      }
      renderItem={({ item: e }) =>
        e.kind === 'message' ? (
          <FinalCaption
            text={e.m.text}
            startedAt={e.m.started_at}
            timestampSource={e.m.timestamp_source}
            edited={isEdited(e.m)}
            timeZone={timezone}
          />
        ) : (
          <GapMarker
            gap={{
              reason: e.g.reason,
              startedAt: e.g.started_at,
              endedAt: e.g.ended_at,
            }}
            timeZone={timezone}
          />
        )
      }
      ListFooterComponent={
        <View style={styles.listHeader}>
          {moreError ? <Banner message={t('common.error')} /> : null}
          {nextCursor ? (
            <Button
              label={t('detail.loadMore')}
              kind="secondary"
              onPress={() => void loadMore()}
            />
          ) : null}
        </View>
      }
      testID="detail-list"
    />
  );
}

export function ConversationDetailScreen({
  route,
}: DetailProps): React.JSX.Element {
  const { conversationId, title, timezone } = route.params;
  const { local } = useApp();
  const opening = useStoreOpening();
  return (
    <Screen scroll={false} testID="screen-detail">
      {opening ? (
        <Loading />
      ) : local.status === 'ready' ? (
        <LocalDetail
          conversationId={conversationId}
          timezone={timezone}
          store={local.store}
          sync={local.sync}
        />
      ) : (
        <OnlineDetail
          conversationId={conversationId}
          title={title}
          timezone={timezone}
        />
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  day: { gap: 8 },
  session: { gap: 8, paddingLeft: 8 },
  // At least 1.5 times the size: dates and titles can contain Indic text.
  date: { fontSize: 22, fontWeight: '700', lineHeight: 33 },
  message: { gap: 6, paddingVertical: 6 },
  panel: { gap: 8 },
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  fill: { flex: 1 },
  list: { gap: 16, paddingBottom: 24 },
  listHeader: { gap: 16 },
});
