/**
 * CI-only entry point for the encrypted-store self-test. Used only when the debug APK is built
 * with -PinaiBundleDebug (see android/app/build.gradle); index.js, Metro and release builds never
 * include this file. MainActivity passes the phase only in debuggable builds.
 *
 * @format
 */

import React from 'react';
import { AppRegistry } from 'react-native';
import App from './App';
import { name as appName } from './app.json';
import StoreSelfTest from './src/selftest/StoreSelfTest';

function Root(props) {
  if (typeof props.inaiSelfTest === 'string') {
    return React.createElement(StoreSelfTest, { phase: props.inaiSelfTest });
  }
  return React.createElement(App, props);
}

AppRegistry.registerComponent(appName, () => Root);
