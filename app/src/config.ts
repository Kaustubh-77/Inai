/**
 * Runtime configuration. Backend URLs are not secrets; no credentials are embedded in the app.
 *
 * Development (`__DEV__`): a local backend. The Android emulator reaches the host as 10.0.2.2; a
 * physical device reaches it as localhost after `adb reverse tcp:8000 tcp:8000`.
 *
 * Release: the environment and endpoints come only from the native build configuration
 * (Gradle properties inaiEnvironment, inaiApiBaseUrl and inaiStreamUrl, validated at build
 * time). They are checked again here; if anything is missing or unsafe the app uses endpoints
 * under the reserved `.invalid` domain, which never resolve, so it fails closed instead of
 * talking to the wrong backend.
 */

import { Platform } from 'react-native';

import NativeBuildInfo from './native/specs/NativeInaiBuildInfo';

export type AppEnvironment = 'dev' | 'staging' | 'production' | 'unconfigured';

export interface AppConfig {
  environment: AppEnvironment;
  apiBaseUrl: string;
  streamUrl: string;
  /**
   * Development only: sign in to the loopback test backend with a test-double token
   * (see DevTestAuthService). Ignored in release builds.
   */
  devTestBackendAuth: boolean;
}

export interface BuildInfo {
  environment: string;
  apiBaseUrl: string;
  streamUrl: string;
}

export const UNCONFIGURED: AppConfig = {
  environment: 'unconfigured',
  apiBaseUrl: 'https://api.invalid',
  streamUrl: 'wss://api.invalid/v1/stream',
  devTestBackendAuth: false,
};

const LOCAL_HOSTS = ['localhost', '10.0.2.2', '[::1]'];

/** Host of an absolute URL with the given scheme, or null if it is not safe for release. */
export function releaseEndpointHost(
  value: string,
  scheme: 'https' | 'wss',
): string | null {
  const match = /^([a-z]+):\/\/([^/?#]*)([^?#]*)$/i.exec(value);
  if (!match || match[1].toLowerCase() !== scheme) {
    return null;
  }
  const authority = match[2];
  if (authority.length === 0 || authority.includes('@')) {
    return null; // no host, or credentials in the URL
  }
  const host = authority.replace(/:\d+$/, '').toLowerCase();
  if (
    host.length === 0 ||
    LOCAL_HOSTS.includes(host) ||
    host.startsWith('127.')
  ) {
    return null;
  }
  return host;
}

/** Release configuration from the native build info; UNCONFIGURED unless everything is valid. */
export function releaseConfig(info: BuildInfo | null | undefined): AppConfig {
  if (!info) {
    return UNCONFIGURED;
  }
  const environment = info.environment;
  if (environment !== 'staging' && environment !== 'production') {
    return UNCONFIGURED;
  }
  const apiHost = releaseEndpointHost(info.apiBaseUrl, 'https');
  const streamHost = releaseEndpointHost(info.streamUrl, 'wss');
  if (apiHost === null || streamHost === null || apiHost !== streamHost) {
    return UNCONFIGURED;
  }
  return {
    environment,
    apiBaseUrl: info.apiBaseUrl.replace(/\/+$/, ''),
    streamUrl: info.streamUrl,
    devTestBackendAuth: false,
  };
}

/** Set to 'device' when testing on a physical phone through `adb reverse`. */
const DEV_TARGET: 'emulator' | 'device' = 'emulator';

function devConfig(): AppConfig {
  const devHost =
    Platform.OS === 'android' && DEV_TARGET === 'emulator'
      ? '10.0.2.2'
      : 'localhost';
  return {
    environment: 'dev',
    apiBaseUrl: `http://${devHost}:8000`,
    streamUrl: `ws://${devHost}:8000/v1/stream`,
    devTestBackendAuth: false,
  };
}

function readBuildInfo(): BuildInfo | null {
  try {
    return NativeBuildInfo ? NativeBuildInfo.getConstants() : null;
  } catch {
    return null;
  }
}

export const config: AppConfig = __DEV__
  ? devConfig()
  : releaseConfig(readBuildInfo());
