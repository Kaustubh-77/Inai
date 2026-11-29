import type { NativeStackScreenProps } from '@react-navigation/native-stack';
import React from 'react';

import { t } from '../i18n/strings';
import type { RootStackParamList } from '../navigation/types';
import { useApp } from '../state/AppContext';
import { useAsync } from '../state/useAsync';
import {
  Banner,
  Body,
  Button,
  Heading,
  Loading,
  Screen,
} from '../ui/components';

type Props = NativeStackScreenProps<RootStackParamList, 'Home'>;

export function HomeScreen({ navigation }: Props): React.JSX.Element {
  const { services } = useApp();
  const [languages, reloadLanguages] = useAsync(
    () => services.api.languages(),
    [services.api],
  );
  const [active, reloadActive] = useAsync(
    () => services.api.activeStream(),
    [services.api],
  );

  const recordingAvailable =
    services.engine.available &&
    languages.status === 'ready' &&
    languages.data.recording_available;
  const pausedElsewhere =
    active.status === 'ready' &&
    active.data !== null &&
    active.data.status === 'paused'
      ? active.data
      : null;
  const liveElsewhere =
    active.status === 'ready' &&
    active.data !== null &&
    active.data.status !== 'paused';

  return (
    <Screen testID="screen-home">
      <Heading>{t('home.title')}</Heading>
      {languages.status === 'loading' ? <Loading /> : null}
      {languages.status === 'offline' ? (
        <Banner message={t('common.offline')} />
      ) : null}
      {languages.status === 'error' ||
      languages.status === 'unauthenticated' ? (
        <Banner message={t('common.error')} tone="danger" />
      ) : null}
      {!services.engine.available ? (
        <Banner message={t('permission.engineUnavailable')} />
      ) : null}
      {languages.status === 'ready' && !languages.data.recording_available ? (
        <Banner message={t('home.noLanguages')} testID="no-languages" />
      ) : null}
      {pausedElsewhere || liveElsewhere ? (
        <Banner message={t('home.activeElsewhere')} />
      ) : null}
      {pausedElsewhere ? (
        <Button
          label={t('home.endPaused')}
          kind="secondary"
          onPress={() => {
            services.api
              .endPausedStream(pausedElsewhere.client_stream_id)
              .finally(reloadActive);
          }}
        />
      ) : null}
      <Button
        label={t('home.startConversation')}
        hint={t('home.startConversationHint')}
        large
        disabled={!recordingAvailable}
        onPress={() => navigation.navigate('Recording', { mode: 'specific' })}
        testID="start-conversation"
      />
      <Button
        label={t('home.startDay')}
        hint={t('home.startDayHint')}
        large
        kind="secondary"
        disabled={!recordingAvailable}
        onPress={() =>
          navigation.navigate('Recording', { mode: 'full_day_hybrid' })
        }
        testID="start-day"
      />
      <Button
        label={t('home.history')}
        kind="secondary"
        onPress={() => navigation.navigate('History')}
        testID="open-history"
      />
      <Button
        label={t('home.settings')}
        kind="secondary"
        onPress={() => navigation.navigate('Settings')}
        testID="open-settings"
      />
      {languages.status !== 'ready' && languages.status !== 'loading' ? (
        <Button
          label={t('common.retry')}
          kind="secondary"
          onPress={reloadLanguages}
        />
      ) : null}
      <Body muted>{t('app.promise')}</Body>
    </Screen>
  );
}
