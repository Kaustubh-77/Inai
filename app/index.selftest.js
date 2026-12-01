/**
 * CI-only entry point for the encrypted-store and privacy-screen self-tests. Used only when the debug APK is built
 * with -PinaiBundleDebug (see android/app/build.gradle); index.js, Metro and release builds never
 * include this file. MainActivity passes the phase only in debuggable builds.
 *
 * @format
 */

import React from 'react';
import { AppRegistry } from 'react-native';
import App from './App';
import { name as appName } from './app.json';
import PrivacySelfTest from './src/selftest/PrivacySelfTest';
import RecordSelfTest from './src/selftest/RecordSelfTest';
import StoreSelfTest from './src/selftest/StoreSelfTest';

function Root(props) {
  const phase = props.inaiSelfTest;
  if (phase === 'e2e-record') {
    return React.createElement(RecordSelfTest);
  }
  if (typeof phase === 'string' && phase.startsWith('privacy-')) {
    return React.createElement(PrivacySelfTest, { phase });
  }
  if (typeof phase === 'string') {
    return React.createElement(StoreSelfTest, { phase });
  }
  return React.createElement(App, props);
}

AppRegistry.registerComponent(appName, () => Root);
