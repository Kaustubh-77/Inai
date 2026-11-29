/**
 * Codegen spec for the native audio engine TurboModule (New Architecture).
 *
 * Payloads are plain objects; `src/native/parse.ts` validates them into the typed contract in
 * `engineTypes.ts`. Events are delivered through the module's event emitter on the channels
 * `InaiEngineState` and `InaiStreamEvent`. No method or event carries audio.
 */

import type { TurboModule } from 'react-native';
import { TurboModuleRegistry } from 'react-native';

export interface Spec extends TurboModule {
  requestPermission(): Promise<string>;
  getPermissionState(): Promise<string>;
  getPlatformCapabilities(): Promise<Object>;
  configureEngine(config: Object): Promise<void>;
  getEngineStatus(): Promise<Object>;
  startCapture(params: Object): Promise<void>;
  pauseCapture(): Promise<void>;
  resumeCapture(): Promise<void>;
  stopCapture(): Promise<void>;
  requestNewConversation(): Promise<void>;
  updateAuthToken(token: string): Promise<void>;
  // Required by NativeEventEmitter.
  addListener(eventName: string): void;
  removeListeners(count: number): void;
}

export default TurboModuleRegistry.get<Spec>('InaiAudioEngine');
