import type { NativeStackScreenProps } from '@react-navigation/native-stack';
import React, { useEffect, useState } from 'react';
import {
  FlatList,
  Linking,
  ScrollView,
  StyleSheet,
  Text,
  Vibration,
  View,
} from 'react-native';

import { newId } from '../api/client';
import {
  isActivePhase,
  isAlertPhase,
  interruptionKey,
  timelineKey,
  type TimelineItem,
} from '../domain/recording';
import type { Language } from '../domain/types';
import { t, tDynamic, type StringKey } from '../i18n/strings';
import type { PermissionState } from '../native/engineTypes';
import type { RootStackParamList } from '../navigation/types';
import { useApp } from '../state/AppContext';
import { useAsync } from '../state/useAsync';
import { ALERT_VIBRATION, useRecording } from '../state/useRecording';
import {
  FinalCaption,
  GapMarker,
  PartialCaption,
  SegmentMarker,
} from '../ui/captions';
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
  const { services, prefs, update, refreshConsent } = useApp();
  const { engine } = services;
  const [permission, setPermission] = useState<PermissionState | null>(null);
  // On until the engine reports that the device cannot vibrate, so an early alert is never
  // silent and visual-only.
  const [haptics, setHaptics] = useState(true);
  // Full-Day: the day being recorded (memory only; the server owns the day's state).
  const [dayId, setDayId] = useState<string | null>(null);
  const [dayContinued, setDayContinued] = useState(false);
  const [dayError, setDayError] = useState(false);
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
      () => undefined,
    );
  }, [engine]);

  useEffect(() => {
    if (dayError && haptics) {
      Vibration.vibrate(ALERT_VIBRATION);
    }
  }, [dayError, haptics]);

  // The server refused the recording for missing consent: ask again, which shows the notices.
  useEffect(() => {
    if (view.warning === 'consent_required') {
      refreshConsent();
    }
  }, [view.warning, refreshConsent]);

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
    if (mode === 'full_day_hybrid') {
      // One open day per user: an interrupted or paused day continues instead of a second one.
      let opened: { dayId: string; resumed: boolean };
      try {
        opened = await services.api.openDay({
          id: newId(),
          local_date: localDate,
          timezone,
        });
      } catch {
        setDayError(true);
        return;
      }
      setDayId(opened.dayId);
      setDayContinued(opened.resumed);
      await recording.start({
        mode,
        streamId: newId(),
        daySessionId: opened.dayId,
        language: language.code,
        localDate,
        timezone,
      });
      return;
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

  const stop = async () => {
    await recording.stop();
    if (mode === 'full_day_hybrid' && dayId) {
      // Ending the stream completes the day on the server; End Day also covers a stop the
      // server did not confirm. Best effort: an offline failure leaves the day for later.
      await services.api.endDay(dayId).catch(() => undefined);
    }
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
            label={`${l.display_name_native} (${l.display_name_en})`}
            kind={l.code === prefs.language ? 'primary' : 'secondary'}
            selected={l.code === prefs.language}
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
        {recording.error || dayError ? (
          <Banner message={t('common.error')} tone="danger" />
        ) : null}
        {view.phase === 'stopped' && mode === 'full_day_hybrid' && dayId ? (
          <Button
            label={t('recording.viewDay')}
            kind="secondary"
            onPress={() => navigation.navigate('History')}
            testID="recording-view-day"
          />
        ) : null}
        {view.phase === 'stopped' &&
        mode === 'specific' &&
        view.engine.conversationId ? (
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
          label={
            mode === 'full_day_hybrid'
              ? t('home.startDay')
              : t('home.startConversation')
          }
          large
          disabled={!language || !audioFormat || recording.busy}
          onPress={() => {
            setDayError(false);
            void start();
          }}
          testID="recording-start"
        />
      </Screen>
    );
  }

  const stateLabel = t(`recording.state.${view.phase}` as StringKey);
  const alert = isAlertPhase(view.phase);
  // An open capture gap keeps a banner visible even if its marker scrolls out of view.
  const gapOpen = view.timeline.some(
    item => item.kind === 'gap' && item.item.endedAt === null,
  );
  const renderItem = ({ item }: { item: TimelineItem }) =>
    item.kind === 'final' ? (
      <FinalCaption
        text={item.item.text}
        startedAt={item.item.startedAt}
        timestampSource={item.item.timestampSource}
      />
    ) : item.kind === 'gap' ? (
      <GapMarker gap={item.item} />
    ) : (
      <SegmentMarker segment={item.item} />
    );

  return (
    <Screen scroll={false} testID="screen-recording">
      {/* Status and banners scroll within a bounded area so that, at large font sizes, the
          Pause/Stop controls below always stay on screen. */}
      <ScrollView style={styles.header} testID="recording-header">
        <View style={styles.headerContent}>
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
          {view.engine.resumeRequiresUserAction &&
          view.phase === 'interrupted' ? (
            <Body>{t('recording.resumeNeedsYou')}</Body>
          ) : null}
          {dayContinued ? (
            <Body muted>{t('recording.dayContinued')}</Body>
          ) : null}
          {gapOpen && !alert ? (
            <Banner message={t('recording.gapOpen')} testID="gap-banner" />
          ) : null}
          {view.warning ? (
            <Banner
              message={tDynamic(`warning.${view.warning}`, 'warning.generic')}
            />
          ) : null}
        </View>
      </ScrollView>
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
          label={
            mode === 'full_day_hybrid'
              ? t('recording.endDay')
              : t('recording.stop')
          }
          large
          kind="danger"
          onPress={() => void stop()}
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
        keyExtractor={timelineKey}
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
  header: { flexGrow: 0, maxHeight: '45%' },
  headerContent: { gap: 16 },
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
