/**
 * Codegen spec for the local-store key module (A2). The database key is created and kept by the
 * platform (Android Keystore wrapping, iOS Keychain). `getDatabaseKey` hands it to JS only so it
 * can be passed straight to SQLCipher when the database opens; callers must not store or log it.
 */

import type { TurboModule } from 'react-native';
import { TurboModuleRegistry } from 'react-native';

export interface Spec extends TurboModule {
  /** SQLCipher raw-key literal (`x'...'`), creating the key on first use. */
  getDatabaseKey(): Promise<string>;
  hasDatabaseKey(): Promise<boolean>;
  /** Deletes the key; the encrypted database becomes unreadable and must be deleted. */
  deleteDatabaseKey(): Promise<void>;
  /** True if the named database file has a plaintext SQLite header (not encrypted). */
  isPlaintextDatabase(name: string): Promise<boolean>;
  /** Deletes the named database file and its journal files, without opening it. */
  deleteDatabaseFile(name: string): Promise<void>;
}

export default TurboModuleRegistry.get<Spec>('InaiKeyStore');
