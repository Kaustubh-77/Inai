/**
 * Authentication integration point (Firebase Authentication for the MVP).
 *
 * The app talks to `AuthService` only. The Firebase implementation is added once a Firebase
 * project exists (creating one needs owner approval, and sign-in methods are an open decision).
 * Until then `UnconfiguredAuthService` reports that sign-in is unavailable; there is no bypass
 * and no fake token in production code. ID tokens are held by the Firebase SDK only and are
 * never stored or logged by the app.
 */

export interface AuthUser {
  uid: string;
  displayName: string | null;
}

export type AuthState =
  | { status: 'loading' }
  | { status: 'unconfigured' }
  | { status: 'signed_out' }
  | { status: 'signed_in'; user: AuthUser };

export interface AuthService {
  readonly configured: boolean;
  current(): AuthState;
  subscribe(listener: (state: AuthState) => void): () => void;
  /** Fresh or cached Firebase ID token for the backend, or null when signed out. */
  getIdToken(forceRefresh?: boolean): Promise<string | null>;
  signOut(): Promise<void>;
}

export class UnconfiguredAuthService implements AuthService {
  readonly configured = false;
  current(): AuthState {
    return { status: 'unconfigured' };
  }
  subscribe(listener: (state: AuthState) => void): () => void {
    listener(this.current());
    return () => undefined;
  }
  getIdToken(): Promise<string | null> {
    return Promise.resolve(null);
  }
  signOut(): Promise<void> {
    return Promise.resolve();
  }
}
