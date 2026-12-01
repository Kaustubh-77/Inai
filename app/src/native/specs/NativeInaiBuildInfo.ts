/**
 * Codegen spec for build-time configuration (Prompt 15). Android: values come from BuildConfig,
 * set by the release build (inaiEnvironment, inaiApiBaseUrl, inaiStreamUrl). Debug builds report
 * environment "dev" with empty endpoints; src/config.ts then uses the local backend. These values
 * are not secrets. iOS: not implemented yet (Android-first); the module is then absent.
 */

import type { TurboModule } from 'react-native';
import { TurboModuleRegistry } from 'react-native';

export interface Spec extends TurboModule {
  getConstants(): {
    environment: string;
    apiBaseUrl: string;
    streamUrl: string;
  };
}

export default TurboModuleRegistry.get<Spec>('InaiBuildInfo');
