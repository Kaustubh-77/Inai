/**
 * Application services, user preferences and per-account consent.
 *
 * Preferences that should survive restarts (caption size, contrast, announcements, privacy
 * screen, language) are kept in device settings (Android SharedPreferences, excluded from
 * backups). Consent is per account and confirmed by the server (`GET /v1/me`); the last
 * confirmed state is cached so offline reading works after a restart, while the server still
 * checks consent on every new recording. Signing out clears per-account state.
 * Services are injected so screens can be tested with fakes. The encrypted local store opens
 * for the signed-in account and closes when no one is signed in.
 */

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

import { ApiError, type ApiClient, type RequiredNotice } from '../api/client';
import type { AuthService, AuthState } from '../auth/AuthService';
import type { AppLanguageCode } from '../domain/types';
import type { NativeAudioEngine } from '../native/engineTypes';
import type { LocalData, LocalDataState } from '../store/LocalData';
import {
  CONSENT_KEY,
  PREFS_KEY,
  parseConsentCache,
  parseStoredPreferences,
  serializePreferences,
  type DeviceSettingsStore,
} from './deviceSettings';
import { installTokenBridge } from './tokenBridge';
import {
  CAPTION_SCALE,
  highContrast,
  standard,
  type Palette,
} from '../ui/theme';

export interface Services {
  auth: AuthService;
  api: ApiClient;
  engine: NativeAudioEngine;
  /** Backend WebSocket URL handed to the native engine; never contains a token. */
  streamUrl: string;
  /** Encrypted offline store; null where it is not available (online-only). */
  localData: LocalData | null;
  /** Device-local settings; absent or null: preferences stay in memory. */
  deviceSettings?: DeviceSettingsStore | null;
}

export interface Preferences {
  onboarded: boolean;
  /** Development-only preview without an account: local consent, never sent anywhere. */
  consentAccepted: boolean;
  /** Development-only preview without an account; never available in release builds. */
  previewWithoutAccount: boolean;
  captionScale: number;
  highContrast: boolean;
  announceFinals: boolean;
  hideInAppSwitcher: boolean;
  language: AppLanguageCode | null;
}

export const DEFAULT_PREFERENCES: Preferences = {
  onboarded: false,
  consentAccepted: false,
  previewWithoutAccount: false,
  captionScale: 1,
  highContrast: false,
  announceFinals: true,
  hideInAppSwitcher: false,
  // No default language is assumed; the user picks a verified one.
  language: null,
};

export type ConsentView =
  | { status: 'none' }
  | { status: 'checking' }
  | { status: 'required'; notices: RequiredNotice[] }
  | { status: 'complete' }
  /** Not confirmed and the server could not be reached: the user can retry. */
  | { status: 'error' };

interface AppContextValue {
  services: Services;
  auth: AuthState;
  local: LocalDataState;
  prefs: Preferences;
  /** False until stored preferences have been read (the app shows a loading state). */
  prefsLoaded: boolean;
  palette: Palette;
  consent: ConsentView;
  /** Records acknowledgement of the notices currently shown. Throws on failure. */
  acceptConsent: () => Promise<void>;
  /** Asks the server again (for example after a recording was refused for consent). */
  refreshConsent: () => void;
  update: (patch: Partial<Preferences>) => void;
}

const AppContext = createContext<AppContextValue | null>(null);

export function clampCaptionScale(value: number): number {
  return Math.min(CAPTION_SCALE.max, Math.max(CAPTION_SCALE.min, value));
}

function normalise(current: Preferences, patch: Partial<Preferences>) {
  const next = { ...current, ...patch };
  next.captionScale = clampCaptionScale(next.captionScale);
  if (!__DEV__) {
    next.previewWithoutAccount = false;
    next.consentAccepted = false;
  }
  return next;
}

const noticeKey = (n: { type: string; version: string }) =>
  `${n.type}:${n.version}`;

export function AppProvider({
  services,
  initialPreferences,
  children,
}: {
  services: Services;
  initialPreferences?: Partial<Preferences>;
  children: React.ReactNode;
}): React.JSX.Element {
  const store = services.deviceSettings ?? null;
  const [auth, setAuth] = useState<AuthState>(() => services.auth.current());
  const [prefs, setPrefs] = useState<Preferences>(() =>
    normalise(DEFAULT_PREFERENCES, initialPreferences ?? {}),
  );
  const [prefsLoaded, setPrefsLoaded] = useState(store === null);
  const [consent, setConsent] = useState<ConsentView>({ status: 'none' });
  const [local, setLocal] = useState<LocalDataState>(
    () => services.localData?.state ?? { status: 'closed' },
  );

  useEffect(() => services.auth.subscribe(setAuth), [services.auth]);
  useEffect(
    () => services.localData?.subscribe(setLocal),
    [services.localData],
  );

  // Load stored preferences once; explicitly passed preferences (tests) take precedence.
  const initialRef = useRef(initialPreferences);
  useEffect(() => {
    if (!store) {
      return;
    }
    let cancelled = false;
    store
      .get(PREFS_KEY)
      .catch(() => null)
      .then(raw => {
        if (cancelled) {
          return;
        }
        const stored = parseStoredPreferences(raw);
        setPrefs(current =>
          normalise(current, { ...stored, ...initialRef.current }),
        );
        setPrefsLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [store]);

  // Persist after loading (never before, or defaults would overwrite stored values).
  useEffect(() => {
    if (store && prefsLoaded) {
      store.set(PREFS_KEY, serializePreferences(prefs)).catch(() => undefined);
    }
  }, [store, prefsLoaded, prefs]);

  // Privacy screen (FLAG_SECURE on Android).
  useEffect(() => {
    if (store && prefsLoaded) {
      store.setSecureScreen(prefs.hideInAppSwitcher).catch(() => undefined);
    }
  }, [store, prefsLoaded, prefs.hideInAppSwitcher]);

  const uid = auth.status === 'signed_in' ? auth.user.uid : null;
  const uidRef = useRef(uid);
  uidRef.current = uid;

  const openedUid = useRef<string | null>(null);
  useEffect(() => {
    const localData = services.localData;
    if (!localData) {
      return;
    }
    if (uid) {
      openedUid.current = uid;
      void localData.openFor(uid);
    } else if (
      openedUid.current !== null &&
      localData.state.status !== 'closed'
    ) {
      // Signed out without going through Settings (for example a revoked or expired session,
      // or a deleted account): the store is wiped like any sign-out (A12), never left at rest.
      openedUid.current = null;
      localData.wipe().catch(() => undefined);
    } else {
      openedUid.current = null;
      localData.close();
    }
  }, [services.localData, uid]);
  // The native engine asks for fresh tokens (re-auth before expiry, reconnects).
  useEffect(
    () => installTokenBridge(services.engine, services.auth),
    [services.engine, services.auth],
  );

  // Per-account state never outlives the account: on sign-out the language choice and the
  // consent cache are cleared, so the next account starts fresh.
  const previousUid = useRef<string | null>(uid);
  useEffect(() => {
    if (previousUid.current && previousUid.current !== uid) {
      setPrefs(current => normalise(current, { language: null }));
      store?.remove(CONSENT_KEY).catch(() => undefined);
    }
    previousUid.current = uid;
  }, [uid, store]);

  const checkConsent = useCallback(
    async (forUid: string) => {
      const cached = parseConsentCache(
        store ? await store.get(CONSENT_KEY).catch(() => null) : null,
      );
      const cachedOk = cached?.uid === forUid;
      if (uidRef.current !== forUid) {
        return;
      }
      setConsent(cachedOk ? { status: 'complete' } : { status: 'checking' });
      try {
        const me = await services.api.me();
        if (uidRef.current !== forUid) {
          return;
        }
        if (me.consents.complete) {
          setConsent({ status: 'complete' });
          const cache = {
            uid: forUid,
            notices: me.consents.required.map(noticeKey),
          };
          store?.set(CONSENT_KEY, JSON.stringify(cache)).catch(() => undefined);
        } else {
          setConsent({ status: 'required', notices: me.consents.required });
          store?.remove(CONSENT_KEY).catch(() => undefined);
        }
      } catch (e) {
        if (e instanceof ApiError && e.code === 'account_deleted') {
          // The account was deleted (here or on another device): sign out, which also wipes
          // the local store. Its data must not stay readable on this device.
          services.auth.signOut().catch(() => undefined);
          return;
        }
        if (uidRef.current === forUid && !cachedOk) {
          setConsent({ status: 'error' });
        }
      }
    },
    [services.api, services.auth, store],
  );

  useEffect(() => {
    if (uid) {
      void checkConsent(uid);
    } else {
      setConsent({ status: 'none' });
    }
  }, [uid, checkConsent]);

  const refreshConsent = useCallback(() => {
    if (uidRef.current) {
      void checkConsent(uidRef.current);
    }
  }, [checkConsent]);

  const acceptConsent = useCallback(async () => {
    const forUid = uidRef.current;
    if (!forUid || consent.status !== 'required') {
      return;
    }
    try {
      const state = await services.api.acceptConsents(consent.notices, null);
      if (uidRef.current !== forUid) {
        return;
      }
      if (state.complete) {
        setConsent({ status: 'complete' });
        const cache = { uid: forUid, notices: state.required.map(noticeKey) };
        store?.set(CONSENT_KEY, JSON.stringify(cache)).catch(() => undefined);
      } else {
        setConsent({ status: 'required', notices: state.required });
      }
    } catch (e) {
      if (e instanceof ApiError && e.code === 'notice_outdated') {
        void checkConsent(forUid);
      }
      throw e;
    }
  }, [consent, services.api, store, checkConsent]);

  const value = useMemo<AppContextValue>(
    () => ({
      services,
      auth,
      local,
      prefs,
      prefsLoaded,
      palette: prefs.highContrast ? highContrast : standard,
      consent,
      acceptConsent,
      refreshConsent,
      update: patch => setPrefs(current => normalise(current, patch)),
    }),
    [
      services,
      auth,
      local,
      prefs,
      prefsLoaded,
      consent,
      acceptConsent,
      refreshConsent,
    ],
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const value = useContext(AppContext);
  if (!value) {
    throw new Error('useApp must be used inside AppProvider');
  }
  return value;
}
