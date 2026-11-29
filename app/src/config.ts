/**
 * Runtime configuration. Backend URLs are not secrets; no credentials are embedded in the app.
 * Development defaults point at a local backend (Android emulator host alias); release builds
 * must set real HTTPS/WSS endpoints before staging (Prompt 15).
 */

import { Platform } from 'react-native';

const devHost = Platform.OS === 'android' ? '10.0.2.2' : 'localhost';

export interface AppConfig {
  apiBaseUrl: string;
  streamUrl: string;
}

export const config: AppConfig = __DEV__
  ? {
      apiBaseUrl: `http://${devHost}:8000`,
      streamUrl: `ws://${devHost}:8000/v1/stream`,
    }
  : {
      apiBaseUrl: 'https://api.invalid',
      streamUrl: 'wss://api.invalid/v1/stream',
    };
