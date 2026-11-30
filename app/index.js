/**
 * @format
 */

import React from 'react';
import { AppRegistry } from 'react-native';
import App from './App';
import { name as appName } from './app.json';

/**
 * Debuggable builds can be launched into the encrypted-store self-test (CI emulator job) through
 * a launch option set by MainActivity. In release builds `__DEV__` is false, so this branch and
 * the self-test module are removed.
 */
function Root(props) {
  if (__DEV__ && typeof props.inaiSelfTest === 'string') {
    const StoreSelfTest = require('./src/selftest/StoreSelfTest').default;
    return React.createElement(StoreSelfTest, { phase: props.inaiSelfTest });
  }
  return React.createElement(App, props);
}

AppRegistry.registerComponent(appName, () => Root);
