/**
 * Application services and user preferences.
 *
 * Preferences live in memory for now; they move to the encrypted local store with T3.4
 * (Prompt 13). Services are injected so screens can be tested with fakes.
 */

import React, {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';

import type { ApiClient } from '../api/client';
import type { AuthService, AuthState } from '../auth/AuthService';
import type { AppLanguageCode } from '../domain/types';
import type { NativeAudioEngine } from '../native/engineTypes';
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
}

export interface Preferences {
  onboarded: boolean;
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

interface AppContextValue {
  services: Services;
  auth: AuthState;
  prefs: Preferences;
  palette: Palette;
  update: (patch: Partial<Preferences>) => void;
}

const AppContext = createContext<AppContextValue | null>(null);

export function clampCaptionScale(value: number): number {
  return Math.min(CAPTION_SCALE.max, Math.max(CAPTION_SCALE.min, value));
}

export function AppProvider({
  services,
  initialPreferences,
  children,
}: {
  services: Services;
  initialPreferences?: Partial<Preferences>;
  children: React.ReactNode;
}): React.JSX.Element {
  const [auth, setAuth] = useState<AuthState>(() => services.auth.current());
  const [prefs, setPrefs] = useState<Preferences>({
    ...DEFAULT_PREFERENCES,
    ...initialPreferences,
  });

  useEffect(() => services.auth.subscribe(setAuth), [services.auth]);
  // The native engine asks for fresh tokens (re-auth before expiry, reconnects).
  useEffect(
    () => installTokenBridge(services.engine, services.auth),
    [services.engine, services.auth],
  );

  const value = useMemo<AppContextValue>(
    () => ({
      services,
      auth,
      prefs,
      palette: prefs.highContrast ? highContrast : standard,
      update: patch =>
        setPrefs(current => {
          const next = { ...current, ...patch };
          next.captionScale = clampCaptionScale(next.captionScale);
          if (!__DEV__) {
            next.previewWithoutAccount = false;
          }
          return next;
        }),
    }),
    [services, auth, prefs],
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
