import React from 'react';
import { Alert, StyleSheet, View } from 'react-native';

import { t } from '../i18n/strings';
import { useApp } from '../state/AppContext';
import { useAsync } from '../state/useAsync';
import { FinalCaption } from '../ui/captions';
import {
  Banner,
  Body,
  Button,
  Heading,
  Screen,
  Toggle,
} from '../ui/components';
import { CAPTION_SCALE } from '../ui/theme';

export function SettingsScreen(): React.JSX.Element {
  const { services, prefs, update } = useApp();
  const [languages] = useAsync(() => services.api.languages(), [services.api]);
  const percent = Math.round(prefs.captionScale * 100);

  const finishSignOut = async () => {
    // Sign-out wipes the encrypted local store and its key (A12).
    await services.localData?.wipe().catch(() => undefined);
    await services.auth.signOut();
    update({ previewWithoutAccount: false });
  };

  const signOut = async () => {
    const unsynced = (await services.localData?.unsyncedCount()) ?? 0;
    if (unsynced === 0) {
      await finishSignOut();
      return;
    }
    // Warn first: queued edits not yet on the server would be lost.
    Alert.alert(
      t('settings.signOutUnsyncedTitle'),
      t('settings.signOutUnsynced', { count: unsynced }),
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: t('settings.signOutAnyway'),
          style: 'destructive',
          onPress: () => void finishSignOut(),
        },
      ],
    );
  };

  return (
    <Screen testID="screen-settings">
      <Heading>{t('settings.title')}</Heading>

      <Body>{t('settings.captionSize')}</Body>
      <View style={styles.row}>
        <Button
          label="A-"
          hint={t('settings.smaller')}
          kind="secondary"
          disabled={prefs.captionScale <= CAPTION_SCALE.min}
          onPress={() =>
            update({ captionScale: prefs.captionScale - CAPTION_SCALE.step })
          }
          testID="caption-smaller"
          style={styles.flex}
        />
        <Button
          label="A+"
          hint={t('settings.larger')}
          kind="secondary"
          disabled={prefs.captionScale >= CAPTION_SCALE.max}
          onPress={() =>
            update({ captionScale: prefs.captionScale + CAPTION_SCALE.step })
          }
          testID="caption-larger"
          style={styles.flex}
        />
      </View>
      <Body muted>{t('settings.captionSizeValue', { percent })}</Body>
      <FinalCaption
        text={
          'Inai \u0B87\u0BA3\u0BC8 \u0C07\u0C28\u0C48 \u0CA8\u0CAE\u0CB8\u0CCD\u0C95\u0CBE\u0CB0 \u0D2E\u0D32\u0D2F\u0D3E\u0D33\u0D02 \u0939\u093F\u0928\u094D\u0926\u0940'
        }
        startedAt={null}
        timestampSource="provider_offsets"
      />

      <Toggle
        label={t('settings.highContrast')}
        value={prefs.highContrast}
        onChange={v => update({ highContrast: v })}
        testID="toggle-contrast"
      />
      <Toggle
        label={t('settings.announceFinals')}
        value={prefs.announceFinals}
        onChange={v => update({ announceFinals: v })}
      />
      <Toggle
        label={t('settings.hideInSwitcher')}
        value={prefs.hideInAppSwitcher}
        onChange={v => update({ hideInAppSwitcher: v })}
      />

      <Body>{t('settings.language')}</Body>
      {languages.status === 'ready' && languages.data.languages.length === 0 ? (
        <Banner message={t('settings.noLanguage')} />
      ) : null}
      {languages.status === 'ready'
        ? languages.data.languages.map(l => (
            <Button
              key={l.code}
              label={`${l.display_name_native} (${l.display_name_en})${
                l.code === prefs.language ? ' \u2713' : ''
              }`}
              kind={l.code === prefs.language ? 'primary' : 'secondary'}
              onPress={() => update({ language: l.code })}
            />
          ))
        : null}

      <Button
        label={t('settings.signOut')}
        kind="danger"
        onPress={() => void signOut()}
        testID="settings-sign-out"
      />
    </Screen>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', gap: 12 },
  flex: { flex: 1 },
});
