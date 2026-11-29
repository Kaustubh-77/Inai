/**
 * Answers the native engine's `auth.token_required` requests with a fresh Firebase ID token
 * while JS is running. The token goes straight to native memory; it is never stored or logged
 * here. When JS is suspended the engine buffers and records honest gaps instead.
 */

import type { AuthService } from '../auth/AuthService';
import type { NativeAudioEngine, Unsubscribe } from '../native/engineTypes';

export function installTokenBridge(
  engine: NativeAudioEngine,
  auth: AuthService,
): Unsubscribe {
  let inFlight = false;
  return engine.subscribeToStreamEvents(event => {
    if (event.type !== 'auth.token_required' || inFlight) {
      return;
    }
    inFlight = true;
    auth
      .getIdToken(true)
      .then(token => (token ? engine.updateAuthToken(token) : undefined))
      .catch(() => undefined)
      .finally(() => {
        inFlight = false;
      });
  });
}
