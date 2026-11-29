import type { AuthService, AuthState } from '../src/auth/AuthService';
import { FakeAudioEngine } from '../src/native/fakeEngine';
import { parseStreamEvent } from '../src/native/parse';
import { installTokenBridge } from '../src/state/tokenBridge';

class FakeAuth implements AuthService {
  readonly configured = true;
  calls: boolean[] = [];
  constructor(private token: string | null) {}
  current(): AuthState {
    return { status: 'signed_in', user: { uid: 'u', displayName: null } };
  }
  subscribe(listener: (state: AuthState) => void): () => void {
    listener(this.current());
    return () => undefined;
  }
  getIdToken(forceRefresh?: boolean): Promise<string | null> {
    this.calls.push(forceRefresh === true);
    return Promise.resolve(this.token);
  }
  signOut(): Promise<void> {
    return Promise.resolve();
  }
}

const flush = () => new Promise<void>(resolve => setTimeout(resolve, 0));

describe('token bridge', () => {
  it('answers a native token request with a force-refreshed token', async () => {
    const engine = new FakeAudioEngine();
    const update = jest.spyOn(engine, 'updateAuthToken');
    const auth = new FakeAuth('fresh-token');
    const off = installTokenBridge(engine, auth);
    engine.emitStream({ type: 'auth.token_required' });
    await flush();
    expect(auth.calls).toEqual([true]);
    expect(update).toHaveBeenCalledWith('fresh-token');
    off();
  });

  it('sends nothing when signed out', async () => {
    const engine = new FakeAudioEngine();
    const update = jest.spyOn(engine, 'updateAuthToken');
    installTokenBridge(engine, new FakeAuth(null));
    engine.emitStream({ type: 'auth.token_required' });
    await flush();
    expect(update).not.toHaveBeenCalled();
  });

  it('parses the native request event', () => {
    expect(parseStreamEvent({ type: 'auth.token_required' })).toEqual({
      type: 'auth.token_required',
    });
  });
});

describe('DevTestAuthService', () => {
  it('produces only test-double tokens for the loopback test backend', async () => {
    const { DevTestAuthService } = require('../src/auth/DevTestAuthService');
    const auth = new DevTestAuthService('tester');
    expect(auth.current()).toMatchObject({ status: 'signed_in' });
    await expect(auth.getIdToken()).resolves.toBe('good:tester');
  });
});
