import {
  NavigationContainer,
  DefaultTheme,
  type Theme,
} from '@react-navigation/native';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import React from 'react';

import { t } from '../i18n/strings';
import {
  ConversationDetailScreen,
  HistoryScreen,
} from '../screens/HistoryScreens';
import {
  ConsentScreen,
  OnboardingScreen,
  SignInScreen,
} from '../screens/EntryScreens';
import { HomeScreen } from '../screens/HomeScreen';
import { RecordingScreen } from '../screens/RecordingScreen';
import { SettingsScreen } from '../screens/SettingsScreen';
import { useApp } from '../state/AppContext';
import { Loading, Screen } from '../ui/components';
import type { RootStackParamList } from './types';

const Stack = createNativeStackNavigator<RootStackParamList>();

export type Gate = 'loading' | 'onboarding' | 'signin' | 'consent' | 'app';

/** Journey order: onboarding, sign in, consent, then the app. */
export function gateFor(
  auth: ReturnType<typeof useApp>['auth'],
  prefs: ReturnType<typeof useApp>['prefs'],
  consent: ReturnType<typeof useApp>['consent'] = { status: 'none' },
  prefsLoaded = true,
): Gate {
  if (!prefsLoaded) {
    return 'loading';
  }
  if (!prefs.onboarded) {
    return 'onboarding';
  }
  if (auth.status === 'loading') {
    return 'loading';
  }
  if (auth.status === 'signed_in') {
    // Consent is per account and confirmed by the server (cached for offline restarts).
    if (consent.status === 'complete') {
      return 'app';
    }
    return consent.status === 'required' || consent.status === 'error'
      ? 'consent'
      : 'loading';
  }
  if (__DEV__ && prefs.previewWithoutAccount) {
    return prefs.consentAccepted ? 'app' : 'consent';
  }
  return 'signin';
}

export function RootNavigator(): React.JSX.Element {
  const { auth, prefs, palette, consent, prefsLoaded } = useApp();
  const gate = gateFor(auth, prefs, consent, prefsLoaded);
  const theme: Theme = {
    ...DefaultTheme,
    colors: {
      ...DefaultTheme.colors,
      background: palette.background,
      card: palette.surface,
      text: palette.text,
      border: palette.border,
      primary: palette.primary,
    },
  };

  if (gate === 'loading') {
    return (
      <Screen>
        <Loading />
      </Screen>
    );
  }

  return (
    <NavigationContainer theme={theme}>
      <Stack.Navigator screenOptions={{ headerTitleStyle: { fontSize: 20 } }}>
        {gate === 'onboarding' ? (
          <Stack.Screen
            name="Onboarding"
            component={OnboardingScreen}
            options={{ headerShown: false }}
          />
        ) : gate === 'signin' ? (
          <Stack.Screen
            name="SignIn"
            component={SignInScreen}
            options={{ title: t('signin.title') }}
          />
        ) : gate === 'consent' ? (
          <Stack.Screen
            name="Consent"
            component={ConsentScreen}
            options={{ title: t('consent.title') }}
          />
        ) : (
          <>
            <Stack.Screen
              name="Home"
              component={HomeScreen}
              options={{ title: t('app.name') }}
            />
            <Stack.Screen
              name="Recording"
              component={RecordingScreen}
              // Leaving the screen never stops capture; the native engine keeps the state.
              options={{ title: t('recording.title') }}
            />
            <Stack.Screen
              name="History"
              component={HistoryScreen}
              options={{ title: t('history.title') }}
            />
            <Stack.Screen
              name="ConversationDetail"
              component={ConversationDetailScreen}
              options={{ title: t('detail.title') }}
            />
            <Stack.Screen
              name="Settings"
              component={SettingsScreen}
              options={{ title: t('settings.title') }}
            />
          </>
        )}
      </Stack.Navigator>
    </NavigationContainer>
  );
}
