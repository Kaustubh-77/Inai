import type { NativeStackScreenProps } from '@react-navigation/native-stack';
import React, { useEffect, useState } from 'react';
import { FlatList, Linking, StyleSheet, Text, View } from 'react-native';

import { newId } from '../api/client';
import {
  isActivePhase,
  isAlertPhase,
  interruptionKey,
  type TimelineItem,
} from '../domain/recording';
import type { Language } from '../domain/types';
import { t, tDynamic, type StringKey } from '../i18n/strings';
import type { PermissionState } from '../native/engineTypes';
import type { RootStackParamList } from '../navigation/types';
import { useApp } from '../state/AppContext';
import { useAsync } from '../state/useAsync';
import { useRecording } from '../state/useRecording';
import { FinalCaption, GapMarker, PartialCaption } from '../ui/captions';
import {
  Banner,
  Body,
  Button,
  Heading,
  Loading,
  Screen,
} from '../ui/components';

type Props = NativeStackScreenProps<RootStackParamList, 'Recording'>;

export function localDateAndZone(now: Date = new Date()): {
  localDate: string;
  timezone: string;
} {
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(now);
  const get = (type: string) => parts.find(p => p.type === type)?.value ?? '';
  return {
    localDate: `${get('year')}-${get('month')}-${get('day')}`,
    timezone,
  };
}

function StatusIndicator({
  label,
  recording,
}: {
  label: string;
  recording: boolean;
}) {
  const { palette } = useApp();
  return (
    <View
      style={[
        styles.status,
        { borderColor: palette.border, backgroundColor: palette.surface },
      ]}
      accessible
      accessibilityRole="text"
      accessibilityLiveRegion="polite"
      accessibilityLabel={label}
      testID="recording-status"
    >
      {/* Shape differs by state (filled circle vs square), so state never relies on colour. */}
      <View
        style={[
          recording ? styles.dot : styles.square,
          { backgroundColor: recording ? palette.danger : palette.textMuted },
        ]}
      />
      <Text style={[styles.statusText, { color: palette.text }]}>{label}</Text>
    </View>
  );
}

export function RecordingScreen({
  route,
  navigation,
}: Props): React.JSX.Element {
  const { mode } = route.params;
  const { services, prefs, update } = useApp();
  const { engine } = services;
  const [permission, setPermission] = useState<PermissionState | null>(null);
  const [haptics, setHaptics] = useState(false);
  const [languages] = useAsync(() => services.api.languages(), [services.api]);
  const recording = useRecording(engine, {
    announceFinals: prefs.announceFinals,
    haptics,
  });
  const { view } = recording;

  useEffect(() => {
    engine
      .getPermissionState()
      .then(setPermission, () => setPermission('denied'));
    engine.getPlatformCapabilities().then(
      c => setHaptics(c.haptics),
      () => setHaptics(false),
    );
  }, [engine]);

  const verified: Language[] =
    languages.status === 'ready' ? languages.data.languages : [];
  const language = verified.find(l => l.code === prefs.language) ?? null;
  const audioFormat =
    languages.status === 'ready'
      ? (languages.data.audio_formats ?? [])[0] ?? null
      : null;
  const active = isActivePhase(view.phase);

  const start = async () => {
    if (!language || !audioFormat) {
      return;
    }
    const { localDate, timezone } = localDateAndZone();
    await engine.configureEngine({
      streamUrl: services.streamUrl,
      audioFormat,
    });
    // Fallback while native token refresh is unavailable: hand the current ID token to the
    // engine (memory only). It is sent in the first WebSocket message, never in the URL.
    const token = await services.auth.getIdToken();
    if (token) {
      await engine.updateAuthToken(token);
    }
    await recording.start({
      mode,
      streamId: newId(),
      conversationId: newId(),
      language: language.code,
      localDate,
      timezone,
    });
  };

  if (!engine.available) {
    return (
      <Screen testID="screen-recording">
        <Heading>{t('recording.title')}</Heading>
        <Banner message={t('permission.engineUnavailable')} />
      </Screen>
    );
  }

  if (!active && permission !== 'granted') {
    return (
      <Screen testID="screen-recording">
        <Heading>{t('permission.title')}</Heading>
        <Body>{t('permission.explain')}</Body>
        {permission === null ? <Loading /> : null}
        {permission === 'undetermined' ? (
          <Button
            label={t('permission.allow')}
            onPress={() => engine.requestPermission().then(setPermission)}
            testID="permission-allow"
          />
        ) : null}
        {permission === 'denied' || permission === 'blocked' ? (
          <>
            <Banner
              message={t('permission.denied')}
              testID="permission-denied"
            />
            <Button
              label={t('permission.openSettings')}
              kind="secondary"
              onPress={() => Linking.openSettings()}
            />
          </>
        ) : null}
      </Screen>
    );
  }

  if (!active) {
    return (
      <Screen testID="screen-recording">
        <Heading>{t('recording.title')}</Heading>
        {languages.status === 'loading' ? <Loading /> : null}
        {languages.status === 'offline' ? (
          <Banner message={t('common.offline')} />
        ) : null}
        {languages.status === 'ready' && verified.length === 0 ? (
          <Banner message={t('home.noLanguages')} />
        ) : null}
        {verified.length > 0 ? <Body>{t('recording.language')}</Body> : null}
        {verified.map(l => (
          <Button
            key={l.code}
            label={`${l.display_name_native} (${l.display_name_en})${
              l.code === prefs.language ? ' \u2713' : ''
            }`}
            kind={l.code === prefs.language ? 'primary' : 'secondary'}
            onPress={() => update({ language: l.code })}
            testID={`language-${l.code}`}
          />
        ))}
        {view.phase === 'failed' ? (
          <Banner
            message={tDynamic(
              interruptionKey(view.engine.interruption),
              'interruption.unknown',
            )}
            tone="danger"
          />
        ) : null}
        {recording.error ? (
          <Banner message={t('common.error')} tone="danger" />
        ) : null}
        {view.phase === 'stopped' && view.engine.conversationId ? (
          <Button
            label={t('recording.viewTranscript')}
            kind="secondary"
            onPress={() =>
              navigation.navigate('ConversationDetail', {
                conversationId: view.engine.conversationId as string,
              })
            }
            testID="recording-view-transcript"
          />
        ) : null}
        <Button
          label={t('home.startConversation')}
          large
          disabled={!language || !audioFormat || recording.busy}
          onPress={() => void start()}
          testID="recording-start"
        />
      </Screen>
    );
  }

  const stateLabel = t(`recording.state.${view.phase}` as StringKey);
  const alert = isAlertPhase(view.phase);
  const renderItem = ({ item }: { item: TimelineItem }) =>
    item.kind === 'final' ? (
      <FinalCaption
        text={item.item.text}
        startedAt={item.item.startedAt}
        timestampSource={item.item.timestampSource}
      />
    ) : (
      <GapMarker gap={item.item} />
    );

  return (
    <Screen scroll={false} testID="screen-recording">
      <StatusIndicator
        label={stateLabel}
        recording={view.phase === 'recording'}
      />
      {language ? (
        <Body muted>
          {t('recording.languageActive', {
            language: `${language.display_name_native} (${language.display_name_en})`,
          })}
        </Body>
      ) : null}
      {alert && view.phase !== 'reconnecting' ? (
        <Banner
          message={tDynamic(
            interruptionKey(view.engine.interruption),
            'interruption.unknown',
          )}
          tone="danger"
          testID="interruption-banner"
        />
      ) : null}
      {view.phase === 'reconnecting' ? (
        <Banner message={t('recording.state.reconnecting')} />
      ) : null}
      {view.engine.resumeRequiresUserAction && view.phase === 'interrupted' ? (
        <Body>{t('recording.resumeNeedsYou')}</Body>
      ) : null}
      {view.warning ? (
        <Banner
          message={tDynamic(`warning.${view.warning}`, 'warning.generic')}
        />
      ) : null}
      <View style={styles.controls}>
        {view.phase === 'paused' || view.phase === 'interrupted' ? (
          <Button
            label={t('recording.resume')}
            large
            onPress={() => void recording.resume()}
            disabled={recording.busy}
            style={styles.control}
            testID="recording-resume"
          />
        ) : (
          <Button
            label={t('recording.pause')}
            large
            kind="secondary"
            onPress={() => void recording.pause()}
            disabled={recording.busy || view.phase === 'stopping'}
            style={styles.control}
            testID="recording-pause"
          />
        )}
        <Button
          label={t('recording.stop')}
          large
          kind="danger"
          onPress={() => void recording.stop()}
          disabled={recording.busy || view.phase === 'stopping'}
          style={styles.control}
          testID="recording-stop"
        />
      </View>
      {mode === 'full_day_hybrid' ? (
        <Button
          label={t('recording.newConversation')}
          kind="secondary"
          onPress={() => void recording.newConversation()}
          disabled={recording.busy || view.phase !== 'recording'}
          testID="recording-new-conversation"
        />
      ) : null}
      <FlatList
        style={styles.fill}
        data={view.timeline}
        keyExtractor={item =>
          item.kind === 'final' ? item.item.messageId : item.item.clientGapId
        }
        renderItem={renderItem}
        ListEmptyComponent={
          view.partial ? undefined : <Body muted>{t('recording.waiting')}</Body>
        }
        ListFooterComponent={
          view.partial ? <PartialCaption text={view.partial} /> : undefined
        }
        testID="caption-list"
      />
    </Screen>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  status: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    borderWidth: 2,
    borderRadius: 12,
    padding: 12,
  },
  dot: { width: 20, height: 20, borderRadius: 10 },
  square: { width: 18, height: 18 },
  statusText: { fontSize: 22, fontWeight: '800' },
  controls: { flexDirection: 'row', gap: 12 },
  control: { flex: 1 },
});
