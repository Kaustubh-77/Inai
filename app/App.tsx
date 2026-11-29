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
import { AppProvider, type Services } from './src/state/AppContext';

function defaultAuth(): AuthService {
  // The Firebase implementation replaces this once a Firebase project exists.
  return __DEV__ && config.devTestBackendAuth
    ? new DevTestAuthService()
    : new UnconfiguredAuthService();
}

export function createServices(auth: AuthService = defaultAuth()): Services {
  return {
    auth,
    api: new ApiClient({
      baseUrl: config.apiBaseUrl,
      getToken: () => auth.getIdToken(),
    }),
    engine: createAudioEngine(),
    streamUrl: config.streamUrl,
  };
}

export default function App(): React.JSX.Element {
  const services = useMemo(() => createServices(), []);
  return (
    <SafeAreaProvider>
      <StatusBar barStyle="dark-content" />
      <AppProvider services={services}>
        <RootNavigator />
      </AppProvider>
    </SafeAreaProvider>
  );
}
