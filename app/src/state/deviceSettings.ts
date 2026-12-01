/**
 * Device-local persistence for non-sensitive preferences and the per-account consent cache.
 * Android: native SharedPreferences, excluded from backups. Where the native module is absent
 * (tests, iOS until implemented) values live in memory only.
 *
 * Never store transcripts, tokens or keys here.
 */

import type { AppLanguageCode } from '../domain/types';
import NativeDeviceSettings from '../native/specs/NativeInaiDeviceSettings';

export interface DeviceSettingsStore {
  get(key: string): Promise<string | null>;
  set(key: string, value: string): Promise<void>;
  remove(key: string): Promise<void>;
  setSecureScreen(enabled: boolean): Promise<void>;
  /** False where the platform cannot hide content from the app switcher (no native module). */
  readonly supportsSecureScreen: boolean;
}

export const PREFS_KEY = 'prefs.v1';
export const CONSENT_KEY = 'consent.v1';

export function nativeDeviceSettings(): DeviceSettingsStore | null {
  const native = NativeDeviceSettings;
  if (!native) {
    return null;
  }
  return {
    get: key => native.getValue(key),
    set: (key, value) => native.setValue(key, value),
    remove: key => native.removeValue(key),
    setSecureScreen: enabled => native.setSecureScreen(enabled),
    supportsSecureScreen: true,
  };
}

/** In-memory store (tests). */
export function memoryDeviceSettings(
  initial: Record<string, string> = {},
): DeviceSettingsStore & { values: Map<string, string>; secure: boolean[] } {
  const values = new Map(Object.entries(initial));
  const secure: boolean[] = [];
  return {
    values,
    secure,
    get: async key => values.get(key) ?? null,
    set: async (key, value) => {
      values.set(key, value);
    },
    remove: async key => {
      values.delete(key);
    },
    setSecureScreen: async enabled => {
      secure.push(enabled);
    },
    supportsSecureScreen: true,
  };
}

/** The preferences that survive restarts. Consent and the dev preview flag are not stored. */
export interface StoredPreferences {
  onboarded?: boolean;
  captionScale?: number;
  highContrast?: boolean;
  announceFinals?: boolean;
  hideInAppSwitcher?: boolean;
  language?: AppLanguageCode | null;
}

const LANGUAGE_CODES: ReadonlyArray<string> = [
  'ta',
  'te',
  'kn',
  'ml',
  'hi',
  'en',
];

/** Parses stored preferences, keeping only well-typed fields (a corrupt value is ignored). */
export function parseStoredPreferences(raw: string | null): StoredPreferences {
  if (!raw) {
    return {};
  }
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return {};
  }
  if (!data || typeof data !== 'object') {
    return {};
  }
  const d = data as Record<string, unknown>;
  const out: StoredPreferences = {};
  for (const key of [
    'onboarded',
    'highContrast',
    'announceFinals',
    'hideInAppSwitcher',
  ] as const) {
    if (typeof d[key] === 'boolean') {
      out[key] = d[key] as boolean;
    }
  }
  if (typeof d.captionScale === 'number' && Number.isFinite(d.captionScale)) {
    out.captionScale = d.captionScale;
  }
  if (d.language === null) {
    out.language = null;
  } else if (
    typeof d.language === 'string' &&
    LANGUAGE_CODES.includes(d.language)
  ) {
    out.language = d.language as AppLanguageCode;
  }
  return out;
}

export function serializePreferences(prefs: StoredPreferences): string {
  return JSON.stringify({
    onboarded: prefs.onboarded,
    captionScale: prefs.captionScale,
    highContrast: prefs.highContrast,
    announceFinals: prefs.announceFinals,
    hideInAppSwitcher: prefs.hideInAppSwitcher,
    language: prefs.language ?? null,
  });
}

/**
 * Last consent state confirmed by the server for one account, so offline reading works after a
 * restart. Recording is still checked by the server on every new stream.
 */
export interface ConsentCache {
  uid: string;
  notices: string[];
}

export function parseConsentCache(raw: string | null): ConsentCache | null {
  if (!raw) {
    return null;
  }
  try {
    const d = JSON.parse(raw) as Record<string, unknown>;
    if (
      typeof d.uid === 'string' &&
      Array.isArray(d.notices) &&
      d.notices.every(n => typeof n === 'string')
    ) {
      return { uid: d.uid, notices: d.notices as string[] };
    }
  } catch {
    // corrupt: treated as no cache
  }
  return null;
}
