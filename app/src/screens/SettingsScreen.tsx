import React, { useState } from 'react';
import { Alert, StyleSheet, View } from 'react-native';

import { ApiError } from '../api/client';
import { t } from '../i18n/strings';
import type { CaptureState } from '../native/engineTypes';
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

/** Capture states in which the account must not change (the engine holds its token). */
const BUSY_STATES: ReadonlyArray<CaptureState> = [
  'starting',
  'capturing',
  'paused',
  'interrupted',
  'stopping',
];

type Notice =
  | 'stop_recording_first'
  | 'sign_out_failed'
  | 'delete_incomplete'
  | 'delete_failed'
  | null;

export function SettingsScreen(): React.JSX.Element {
  const { services, prefs, update, auth } = useApp();
  const [languages] = useAsync(() => services.api.languages(), [services.api]);
  const [notice, setNotice] = useState<Notice>(null);
  const [deleting, setDeleting] = useState(false);
  const percent = Math.round(prefs.captionScale * 100);
  const secureScreenAvailable =
    services.deviceSettings?.supportsSecureScreen === true;

  /** Sign-out and deletion are refused while a recording runs: stop it first. */
  const recordingActive = async (): Promise<boolean> => {
    try {
      const status = await services.engine.getEngineStatus();
      return BUSY_STATES.includes(status.captureState);
    } catch {
      return false;
    }
  };

  const finishSignOut = async () => {
    // Sign-out wipes the encrypted local store and its key (A12). A failed wipe is reported,
    // never hidden; the store is also cleared when another account opens it.
    let wiped = true;
    try {
      await services.localData?.wipe();
    } catch {
      wiped = false;
    }
    let signedOut = true;
    try {
      await services.auth.signOut();
    } catch {
      signedOut = false;
    }
    update({ previewWithoutAccount: false, consentAccepted: false });
    setNotice(wiped && signedOut ? null : 'sign_out_failed');
  };

  const signOut = async () => {
    if (await recordingActive()) {
      setNotice('stop_recording_first');
      return;
    }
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

  const deleteAccount = async () => {
    setDeleting(true);
    try {
      await services.api.deleteAccount();
    } catch (e) {
      setDeleting(false);
      const incomplete =
        e instanceof ApiError && e.code === 'account_deletion_incomplete';
      if (incomplete) {
        // The server data is already deleted; only the sign-in account remains. Remove the
        // local copy now instead of keeping it readable until a retry succeeds.
        await services.localData?.wipe().catch(() => undefined);
      }
      setNotice(incomplete ? 'delete_incomplete' : 'delete_failed');
      return;
    }
    // Server data and the sign-in account are gone: remove everything on this device too.
    await finishSignOut();
    setDeleting(false);
  };

  const confirmDelete = async () => {
    if (await recordingActive()) {
      setNotice('stop_recording_first');
      return;
    }
    Alert.alert(t('settings.deleteTitle'), t('settings.deleteBody'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('settings.deleteConfirm'),
        style: 'destructive',
        onPress: () => void deleteAccount(),
      },
    ]);
  };

  const noticeText: Record<Exclude<Notice, null>, string> = {
    stop_recording_first: t('settings.stopRecordingFirst'),
    sign_out_failed: t('settings.signOutFailed'),
    delete_incomplete: t('settings.deleteIncomplete'),
    delete_failed: t('settings.deleteFailed'),
  };

  return (
    <Screen testID="screen-settings">
      <Heading>{t('settings.title')}</Heading>
      {notice ? (
        <Banner message={noticeText[notice]} testID={`settings-${notice}`} />
      ) : null}

      <Body>{t('settings.captionSize')}</Body>
      <View style={styles.row}>
        <Button
          label={t('settings.smaller')}
          kind="secondary"
          disabled={prefs.captionScale <= CAPTION_SCALE.min}
          onPress={() =>
            update({ captionScale: prefs.captionScale - CAPTION_SCALE.step })
          }
          testID="caption-smaller"
          style={styles.flex}
        />
        <Button
          label={t('settings.larger')}
          kind="secondary"
          disabled={prefs.captionScale >= CAPTION_SCALE.max}
          onPress={() =>
            update({ captionScale: prefs.captionScale + CAPTION_SCALE.step })
          }
          testID="caption-larger"
          style={styles.flex}
        />
      </View>
      <Body muted live>
        {t('settings.captionSizeValue', { percent })}
      </Body>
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
      {secureScreenAvailable ? (
        <Toggle
          label={t('settings.hideInSwitcher')}
          value={prefs.hideInAppSwitcher}
          onChange={v => update({ hideInAppSwitcher: v })}
          testID="toggle-secure-screen"
        />
      ) : (
        <Body muted>{t('settings.hideInSwitcherUnavailable')}</Body>
      )}

      <Body>{t('settings.language')}</Body>
      {languages.status === 'ready' && languages.data.languages.length === 0 ? (
        <Banner message={t('settings.noLanguage')} />
      ) : null}
      {languages.status === 'ready'
        ? languages.data.languages.map(l => (
            <Button
              key={l.code}
              label={`${l.display_name_native} (${l.display_name_en})`}
              kind={l.code === prefs.language ? 'primary' : 'secondary'}
              selected={l.code === prefs.language}
              onPress={() => update({ language: l.code })}
            />
          ))
        : null}

      <Button
        label={t('settings.signOut')}
        kind="danger"
        disabled={deleting}
        onPress={() => void signOut()}
        testID="settings-sign-out"
      />
      {auth.status === 'signed_in' ? (
        <Button
          label={
            deleting ? t('settings.deleting') : t('settings.deleteAccount')
          }
          hint={t('settings.deleteAccountHint')}
          kind="danger"
          disabled={deleting}
          onPress={() => void confirmDelete()}
          testID="settings-delete-account"
        />
      ) : null}
    </Screen>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', gap: 12 },
  flex: { flex: 1 },
});
