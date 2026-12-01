/**
 * Codegen spec for device-local settings: non-sensitive preferences (caption size, contrast,
 * announcements, language choice) and the privacy screen. Android stores them in an app-private
 * SharedPreferences file that is excluded from backups. Never store transcripts, tokens or keys
 * here. iOS: not implemented yet (Android-first); the module is then absent and preferences
 * stay in memory.
 */

import type { TurboModule } from 'react-native';
import { TurboModuleRegistry } from 'react-native';

export interface Spec extends TurboModule {
  getValue(key: string): Promise<string | null>;
  setValue(key: string, value: string): Promise<void>;
  removeValue(key: string): Promise<void>;
  /**
   * Hides app content from the recents (app switcher) thumbnail and from screenshots
   * (Android FLAG_SECURE). Persisted natively so it applies from the next cold start before
   * any JS runs.
   */
  setSecureScreen(enabled: boolean): Promise<void>;
}

export default TurboModuleRegistry.get<Spec>('InaiDeviceSettings');
