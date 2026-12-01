/**
 * Runtime self-test of device settings and the privacy screen (CI emulator job, debuggable
 * builds only, reached through index.selftest.js). The CI script checks the window flags and the
 * settings file from outside the app. Synthetic values only.
 *
 *   privacy-on   persist a marker value, read it back, store the "hide in app switcher"
 *                preference (as the Settings screen does) and enable the privacy screen
 *   privacy-off  read the marker after a restart, clear the preference, disable the privacy screen
 */

import React, { useEffect, useState } from 'react';
import { Text, View } from 'react-native';

import NativeDeviceSettings from '../native/specs/NativeInaiDeviceSettings';
import {
  PREFS_KEY,
  parseStoredPreferences,
  serializePreferences,
} from '../state/deviceSettings';

/**
 * Stores the "hide in app switcher" preference as the Settings screen does (AppContext persists
 * it under PREFS_KEY). On a normal cold start AppContext re-applies this stored preference, so
 * setting only the native flag would be overwritten and would not reflect a real user state.
 */
async function storeHideInAppSwitcher(
  native: NonNullable<typeof NativeDeviceSettings>,
  enabled: boolean,
): Promise<void> {
  const current = parseStoredPreferences(await native.getValue(PREFS_KEY));
  await native.setValue(
    PREFS_KEY,
    serializePreferences({ ...current, hideInAppSwitcher: enabled }),
  );
}

export const PRIVACY_MARKER = 'INAI_SETTINGS_MARKER_51c9';

type Phase = 'privacy-on' | 'privacy-off';

function report(phase: string, check: string, ok: boolean, detail = '') {
  // eslint-disable-next-line no-console
  console.log(
    `INAI_SELFTEST|${phase}|${check}|${ok ? 'PASS' : 'FAIL'}|${detail}`,
  );
  return ok;
}

export async function runPrivacySelfTest(phase: Phase): Promise<number> {
  let failures = 0;
  const check = (name: string, ok: boolean, detail?: string) => {
    if (!report(phase, name, ok, detail)) {
      failures += 1;
    }
  };
  try {
    const native = NativeDeviceSettings;
    check('module_available', native !== null);
    if (native) {
      if (phase === 'privacy-on') {
        await native.setValue('selftest.marker', PRIVACY_MARKER);
        check(
          'value_round_trip',
          (await native.getValue('selftest.marker')) === PRIVACY_MARKER,
        );
        let rejected = false;
        try {
          await native.setValue('../escape', 'x');
        } catch {
          rejected = true;
        }
        check('invalid_key_rejected', rejected);
        await storeHideInAppSwitcher(native, true);
        check(
          'preference_stored',
          parseStoredPreferences(await native.getValue(PREFS_KEY))
            .hideInAppSwitcher === true,
        );
        await native.setSecureScreen(true);
        check('secure_screen_on', true);
      } else {
        check(
          'value_persisted_across_restart',
          (await native.getValue('selftest.marker')) === PRIVACY_MARKER,
        );
        await native.removeValue('selftest.marker');
        check(
          'value_removed',
          (await native.getValue('selftest.marker')) === null,
        );
        await storeHideInAppSwitcher(native, false);
        await native.setSecureScreen(false);
        check('secure_screen_off', true);
      }
    }
  } catch (e) {
    failures += 1;
    report(
      phase,
      'unexpected_error',
      false,
      e instanceof Error ? e.name : 'unknown',
    );
  }
  // eslint-disable-next-line no-console
  console.log(`INAI_SELFTEST_DONE|${phase}|failures=${failures}`);
  return failures;
}

/** Each phase runs at most once per process, even if the root mounts again (see StoreSelfTest). */
const startedPhases = new Map<Phase, Promise<number>>();

export function runPrivacySelfTestOnce(phase: Phase): Promise<number> {
  const existing = startedPhases.get(phase);
  if (existing) {
    // eslint-disable-next-line no-console
    console.log(`INAI_SELFTEST_NOTE|${phase}|repeated_mount_reused_result`);
    return existing;
  }
  const run = runPrivacySelfTest(phase);
  startedPhases.set(phase, run);
  return run;
}

export default function PrivacySelfTest({ phase }: { phase: Phase }) {
  const [status, setStatus] = useState('running');
  useEffect(() => {
    void runPrivacySelfTestOnce(phase).then(n =>
      setStatus(n === 0 ? 'passed' : 'failed'),
    );
  }, [phase]);
  return (
    <View>
      <Text>{`Privacy self-test ${phase}: ${status}`}</Text>
    </View>
  );
}
