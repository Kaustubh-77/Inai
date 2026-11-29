/**
 * Runtime configuration. Backend URLs are not secrets; no credentials are embedded in the app.
 * Development defaults point at a local backend: the Android emulator reaches the host as
 * 10.0.2.2; a physical device reaches it as localhost after `adb reverse tcp:8000 tcp:8000`.
 * Release builds must set real HTTPS/WSS endpoints before staging (Prompt 15).
 */

import { Platform } from 'react-native';

export interface AppConfig {
  apiBaseUrl: string;
  streamUrl: string;
  /**
   * Development only: sign in to the loopback test backend with a test-double token
   * (see DevTestAuthService). Ignored in release builds.
   */
  devTestBackendAuth: boolean;
}

/** Set to 'device' when testing on a physical phone through `adb reverse`. */
const DEV_TARGET: 'emulator' | 'device' = 'emulator';
const devHost =
  Platform.OS === 'android' && DEV_TARGET === 'emulator'
    ? '10.0.2.2'
    : 'localhost';

export const config: AppConfig = __DEV__
  ? {
      apiBaseUrl: `http://${devHost}:8000`,
      streamUrl: `ws://${devHost}:8000/v1/stream`,
      devTestBackendAuth: false,
    }
  : {
      apiBaseUrl: 'https://api.invalid',
      streamUrl: 'wss://api.invalid/v1/stream',
      devTestBackendAuth: false,
    };
