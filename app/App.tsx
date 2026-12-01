/**
 * Inai app root: wires services (auth, REST client, native engine) and the navigator.
 */

import React, { useMemo } from 'react';
import { StatusBar } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { ApiClient } from './src/api/client';
import {
  UnconfiguredAuthService,
  type AuthService,
} from './src/auth/AuthService';
import { DevTestAuthService } from './src/auth/DevTestAuthService';
import { config } from './src/config';
import { createAudioEngine } from './src/native/engine';
import { RootNavigator } from './src/navigation/RootNavigator';
import { AppProvider, useApp, type Services } from './src/state/AppContext';
import { nativeDeviceSettings } from './src/state/deviceSettings';
import {
  destroyEncryptedStore,
  openEncryptedDriver,
} from './src/store/encryptedDriver';
import { LocalData } from './src/store/LocalData';

function defaultAuth(): AuthService {
  // The Firebase implementation replaces this once a Firebase project exists.
  return __DEV__ && config.devTestBackendAuth
    ? new DevTestAuthService()
    : new UnconfiguredAuthService();
}

export function createServices(auth: AuthService = defaultAuth()): Services {
  const api = new ApiClient({
    baseUrl: config.apiBaseUrl,
    getToken: () => auth.getIdToken(),
  });
  return {
    auth,
    api,
    engine: createAudioEngine(),
    streamUrl: config.streamUrl,
    localData: new LocalData(
      api,
      () => openEncryptedDriver(),
      () => destroyEncryptedStore(),
    ),
    deviceSettings: nativeDeviceSettings(),
  };
}

/** Status bar icons follow the theme so they stay visible in high-contrast (black) mode. */
function ThemedStatusBar(): React.JSX.Element {
  const { prefs } = useApp();
  return (
    <StatusBar
      barStyle={prefs.highContrast ? 'light-content' : 'dark-content'}
    />
  );
}

export default function App(): React.JSX.Element {
  const services = useMemo(() => createServices(), []);
  return (
    <SafeAreaProvider>
      <AppProvider services={services}>
        <ThemedStatusBar />
        <RootNavigator />
      </AppProvider>
    </SafeAreaProvider>
  );
}
