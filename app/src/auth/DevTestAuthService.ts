/**
 * DEVELOPMENT ONLY: signs in against the loopback test backend
 * (`backend/tests/e2e/fake_stream_server.py`), whose test-double verifier accepts
 * `good:<subject>` tokens. The production backend verifies Firebase ID tokens only and rejects
 * these, so this service cannot authenticate anywhere real. It is constructed only when
 * `__DEV__` is true and `config.devTestBackendAuth` is switched on locally.
 */

import type { AuthService, AuthState } from './AuthService';

export class DevTestAuthService implements AuthService {
  readonly configured = true;

  constructor(private readonly subject: string = 'dev-device-user') {
    if (!__DEV__) {
      throw new Error(
        'DevTestAuthService is available in development builds only',
      );
    }
  }

  current(): AuthState {
    return {
      status: 'signed_in',
      user: { uid: this.subject, displayName: 'Development tester' },
    };
  }

  subscribe(listener: (state: AuthState) => void): () => void {
    listener(this.current());
    return () => undefined;
  }

  getIdToken(): Promise<string | null> {
    return Promise.resolve(`good:${this.subject}`);
  }

  signOut(): Promise<void> {
    return Promise.resolve();
  }
}
