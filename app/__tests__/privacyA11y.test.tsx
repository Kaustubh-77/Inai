/**
 * Prompt 14 (T8.1, T8.2): consent per account, preference persistence and the privacy screen,
 * account deletion, sign-out safety, gap banner, haptics and accessible states.
 */

import React from 'react';
import { Alert, Text, Vibration } from 'react-native';
import ReactTestRenderer, {
  act,
  type ReactTestInstance,
} from 'react-test-renderer';

import { ApiClient } from '../src/api/client';
import type { AuthService, AuthState } from '../src/auth/AuthService';
import { FakeAudioEngine } from '../src/native/fakeEngine';
import { gateFor } from '../src/navigation/RootNavigator';
import { RecordingScreen } from '../src/screens/RecordingScreen';
import { SettingsScreen } from '../src/screens/SettingsScreen';
import {
  AppProvider,
  DEFAULT_PREFERENCES,
  useApp,
  type Services,
} from '../src/state/AppContext';
import {
  CONSENT_KEY,
  PREFS_KEY,
  memoryDeviceSettings,
  parseStoredPreferences,
} from '../src/state/deviceSettings';
import { ALERT_VIBRATION } from '../src/state/useRecording';
import type { LocalData } from '../src/store/LocalData';
import { Button } from '../src/ui/components';
import { contrastRatio, highContrast, standard } from '../src/ui/theme';

jest.mock(
  'react-native-safe-area-context',
  () => jest.requireActual('react-native-safe-area-context/jest/mock').default,
);

const LANGUAGES = {
  languages: [
    {
      code: 'en',
      display_name_native: 'English',
      display_name_en: 'English',
      status: 'verified_streaming',
      limitations: null,
    },
  ],
  recording_available: true,
  audio_formats: ['fake/any'],
};

const NOTICES = [
  { type: 'privacy_notice', version: 'p-1' },
  { type: 'recording_responsibility', version: 'r-1' },
];

class TestAuth implements AuthService {
  readonly configured = true;
  private state: AuthState;
  private listeners = new Set<(s: AuthState) => void>();
  signOut = jest.fn(async () => this.set({ status: 'signed_out' }));
  constructor(uid: string | null) {
    this.state = uid
      ? { status: 'signed_in', user: { uid, displayName: null } }
      : { status: 'signed_out' };
  }
  current() {
    return this.state;
  }
  subscribe(listener: (s: AuthState) => void) {
    this.listeners.add(listener);
    listener(this.state);
    return () => this.listeners.delete(listener);
  }
  getIdToken() {
    return Promise.resolve(this.state.status === 'signed_in' ? 't' : null);
  }
  set(state: AuthState) {
    this.state = state;
    this.listeners.forEach(l => l(state));
  }
}

interface ServerOptions {
  consentComplete?: boolean;
  offline?: boolean;
  deleteStatus?: number;
  /** GET /v1/me answers 401 account_deleted (deleted here or on another device). */
  accountDeleted?: boolean;
}

function server(options: ServerOptions = {}) {
  const calls: Array<{ method: string; path: string; body: unknown }> = [];
  let accepted = options.consentComplete ?? false;
  const consentBody = () => ({
    required: NOTICES.map(n => ({ ...n, accepted })),
    complete: accepted,
  });
  const fetchImpl = jest.fn(async (url: string, init: RequestInit) => {
    if (options.offline) {
      throw new TypeError('network');
    }
    const method = init.method ?? 'GET';
    const path = url.replace('https://api.test', '');
    const body =
      typeof init.body === 'string' ? JSON.parse(init.body) : undefined;
    calls.push({ method, path, body });
    const reply = (status: number, payload?: unknown) => ({
      ok: status < 400,
      status,
      json: async () => payload,
    });
    if (path === '/v1/me' && method === 'GET') {
      if (options.accountDeleted) {
        return reply(401, { code: 'account_deleted' });
      }
      return reply(200, { id: 'u', consents: consentBody() });
    }
    if (path === '/v1/consents') {
      accepted = true;
      return reply(200, consentBody());
    }
    if (path === '/v1/me' && method === 'DELETE') {
      const status = options.deleteStatus ?? 204;
      return status === 204
        ? reply(204)
        : reply(status, { code: 'account_deletion_incomplete' });
    }
    return reply(200, LANGUAGES);
  });
  return { fetchImpl, calls };
}

function makeServices(
  auth: AuthService,
  srv = server(),
  extra: Partial<Services> = {},
): Services {
  return {
    auth,
    api: new ApiClient({
      baseUrl: 'https://api.test',
      getToken: () => auth.getIdToken(),
      fetchImpl: srv.fetchImpl as unknown as typeof fetch,
    }),
    engine: new FakeAudioEngine(),
    streamUrl: 'wss://api.test/v1/stream',
    localData: null,
    ...extra,
  };
}

let ctx: ReturnType<typeof useApp> | null = null;
function Probe() {
  ctx = useApp();
  return null;
}

async function mount(
  services: Services,
  element: React.ReactElement = <Probe />,
  initialPreferences?: Parameters<typeof AppProvider>[0]['initialPreferences'],
) {
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  await act(async () => {
    renderer = ReactTestRenderer.create(
      <AppProvider services={services} initialPreferences={initialPreferences}>
        {element}
        <Probe />
      </AppProvider>,
    );
  });
  return renderer;
}

const byTestId = (root: ReactTestInstance, id: string) =>
  root.findAll(n => n.props.testID === id);

function press(root: ReactTestInstance, id: string) {
  const [node] = root.findAll(
    n => n.props.testID === id && typeof n.props.onPress === 'function',
  );
  return act(async () => {
    node.props.onPress();
  });
}

function texts(root: ReactTestInstance): string {
  return root
    .findAll(n => (n.type as unknown) === 'Text')
    .map(n => n.children.filter(c => typeof c === 'string').join(''))
    .join('|');
}

afterEach(() => {
  ctx = null;
  jest.restoreAllMocks();
});

describe('consent gate', () => {
  const signedIn: AuthState = {
    status: 'signed_in',
    user: { uid: 'a', displayName: null },
  };
  const prefs = { ...DEFAULT_PREFERENCES, onboarded: true };

  it('needs server-confirmed consent for a signed-in account', () => {
    expect(gateFor(signedIn, prefs, { status: 'checking' })).toBe('loading');
    expect(gateFor(signedIn, prefs, { status: 'required', notices: [] })).toBe(
      'consent',
    );
    expect(gateFor(signedIn, prefs, { status: 'error' })).toBe('consent');
    expect(gateFor(signedIn, prefs, { status: 'complete' })).toBe('app');
  });

  it('ignores the local preview flag for a real account', () => {
    const local = { ...prefs, consentAccepted: true };
    expect(gateFor(signedIn, local, { status: 'required', notices: [] })).toBe(
      'consent',
    );
  });

  it('waits for stored preferences before choosing a screen', () => {
    expect(gateFor(signedIn, prefs, { status: 'complete' }, false)).toBe(
      'loading',
    );
  });
});

describe('consent flow', () => {
  it('records the shown notice versions on the server, then opens the app', async () => {
    const srv = server();
    const store = memoryDeviceSettings();
    await mount(
      makeServices(new TestAuth('a'), srv, { deviceSettings: store }),
    );
    expect(ctx?.consent.status).toBe('required');
    await act(async () => {
      await ctx?.acceptConsent();
    });
    const post = srv.calls.find(c => c.path === '/v1/consents');
    expect(post?.body).toEqual({
      consents: [
        { type: 'privacy_notice', notice_version: 'p-1', locale: null },
        {
          type: 'recording_responsibility',
          notice_version: 'r-1',
          locale: null,
        },
      ],
    });
    expect(ctx?.consent.status).toBe('complete');
    expect(JSON.parse(store.values.get(CONSENT_KEY) ?? '{}').uid).toBe('a');
  });

  it('uses the cached consent offline only for the same account', async () => {
    const cache = JSON.stringify({ uid: 'a', notices: ['privacy_notice:p-1'] });
    const offline = server({ offline: true });
    await mount(
      makeServices(new TestAuth('a'), offline, {
        deviceSettings: memoryDeviceSettings({ [CONSENT_KEY]: cache }),
      }),
    );
    expect(ctx?.consent.status).toBe('complete');

    await mount(
      makeServices(new TestAuth('b'), server({ offline: true }), {
        deviceSettings: memoryDeviceSettings({ [CONSENT_KEY]: cache }),
      }),
    );
    expect(ctx?.consent.status).toBe('error');
  });

  it('sign-out clears the consent cache and the language choice', async () => {
    const auth = new TestAuth('a');
    const store = memoryDeviceSettings();
    await mount(
      makeServices(auth, server({ consentComplete: true }), {
        deviceSettings: store,
      }),
      <Probe />,
      { onboarded: true, language: 'en' },
    );
    expect(store.values.has(CONSENT_KEY)).toBe(true);
    await act(async () => {
      auth.set({ status: 'signed_out' });
    });
    expect(store.values.has(CONSENT_KEY)).toBe(false);
    expect(ctx?.prefs.language).toBeNull();
    expect(ctx?.consent.status).toBe('none');
  });

  it('asks again when a recording is refused for missing consent', async () => {
    const srv = server({ consentComplete: true });
    const services = makeServices(new TestAuth('a'), srv);
    const engine = services.engine as FakeAudioEngine;
    await mount(
      services,
      <RecordingScreen
        navigation={{ navigate: jest.fn() } as never}
        route={{ key: 'r', name: 'Recording', params: { mode: 'specific' } }}
      />,
      { language: 'en' },
    );
    const before = srv.calls.filter(c => c.path === '/v1/me').length;
    await act(async () => {
      await engine.startCapture({
        mode: 'specific',
        streamId: 's',
        conversationId: 'c',
        language: 'en',
        localDate: '2026-11-26',
        timezone: 'Asia/Kolkata',
      });
      engine.emitStream({
        type: 'stream.warning',
        streamId: 's',
        code: 'consent_required',
      });
    });
    expect(srv.calls.filter(c => c.path === '/v1/me').length).toBe(before + 1);
  });
});

describe('device preferences', () => {
  it('restores stored preferences and persists changes', async () => {
    const store = memoryDeviceSettings({
      [PREFS_KEY]: JSON.stringify({
        onboarded: true,
        captionScale: 2,
        highContrast: true,
        announceFinals: false,
        hideInAppSwitcher: true,
      }),
    });
    await mount(
      makeServices(new TestAuth(null), server(), { deviceSettings: store }),
    );
    expect(ctx?.prefsLoaded).toBe(true);
    expect(ctx?.prefs).toMatchObject({
      onboarded: true,
      captionScale: 2,
      highContrast: true,
      announceFinals: false,
      hideInAppSwitcher: true,
    });
    expect(store.secure).toContain(true);
    await act(async () => {
      ctx?.update({ hideInAppSwitcher: false, captionScale: 1.5 });
    });
    const saved = JSON.parse(store.values.get(PREFS_KEY) ?? '{}');
    expect(saved).toMatchObject({
      hideInAppSwitcher: false,
      captionScale: 1.5,
    });
    expect(store.secure[store.secure.length - 1]).toBe(false);
    // Consent and the development preview flag are never stored.
    expect(saved).not.toHaveProperty('consentAccepted');
    expect(saved).not.toHaveProperty('previewWithoutAccount');
  });

  it('ignores corrupt or mistyped stored values', () => {
    expect(parseStoredPreferences('{not json')).toEqual({});
    expect(
      parseStoredPreferences(
        JSON.stringify({
          captionScale: 'big',
          language: 'xx',
          highContrast: 1,
        }),
      ),
    ).toEqual({});
  });
});

describe('Settings privacy controls', () => {
  function localData(wipe: () => Promise<void>): LocalData {
    return {
      wipe: jest.fn(wipe),
      unsyncedCount: async () => 0,
      state: { status: 'closed' },
      subscribe: () => () => undefined,
      openFor: async () => undefined,
      close: () => undefined,
    } as unknown as LocalData;
  }

  it('deletes the account on the server, then wipes the device and signs out', async () => {
    jest
      .spyOn(Alert, 'alert')
      .mockImplementation((_t, _m, buttons) => buttons?.[1]?.onPress?.());
    const srv = server({ consentComplete: true });
    const auth = new TestAuth('a');
    const data = localData(async () => undefined);
    const r = await mount(
      makeServices(auth, srv, { localData: data }),
      <SettingsScreen />,
    );
    await press(r.root, 'settings-delete-account');
    expect(
      srv.calls.some(c => c.method === 'DELETE' && c.path === '/v1/me'),
    ).toBe(true);
    expect(data.wipe).toHaveBeenCalled();
    expect(auth.signOut).toHaveBeenCalled();
  });

  it('keeps the user signed in and explains when deletion did not finish', async () => {
    jest
      .spyOn(Alert, 'alert')
      .mockImplementation((_t, _m, buttons) => buttons?.[1]?.onPress?.());
    const auth = new TestAuth('a');
    const data = localData(async () => undefined);
    const r = await mount(
      makeServices(auth, server({ consentComplete: true, deleteStatus: 503 }), {
        localData: data,
      }),
      <SettingsScreen />,
    );
    await press(r.root, 'settings-delete-account');
    expect(
      byTestId(r.root, 'settings-delete_incomplete').length,
    ).toBeGreaterThan(0);
    expect(auth.signOut).not.toHaveBeenCalled();
    // The server data is already gone: the local copy is removed now, not after a retry.
    expect(data.wipe).toHaveBeenCalled();
  });

  it('wipes the local store when the session ends outside Settings', async () => {
    const auth = new TestAuth('a');
    const data = localData(async () => undefined);
    (data as unknown as { state: { status: string } }).state = {
      status: 'ready',
    };
    await mount(
      makeServices(auth, server({ consentComplete: true }), {
        localData: data,
      }),
      <SettingsScreen />,
    );
    expect(data.wipe).not.toHaveBeenCalled();
    await act(async () => {
      auth.set({ status: 'signed_out' }); // for example a revoked or expired session
    });
    expect(data.wipe).toHaveBeenCalledTimes(1);
  });

  it('signs out (and so wipes) when the server reports the account deleted', async () => {
    const auth = new TestAuth('a');
    const data = localData(async () => undefined);
    (data as unknown as { state: { status: string } }).state = {
      status: 'ready',
    };
    await mount(
      makeServices(auth, server({ accountDeleted: true }), {
        localData: data,
      }),
      <SettingsScreen />,
    );
    expect(auth.signOut).toHaveBeenCalled();
    expect(data.wipe).toHaveBeenCalled();
  });

  it('refuses sign-out and deletion while a recording is running', async () => {
    const alert = jest.spyOn(Alert, 'alert');
    const auth = new TestAuth('a');
    const services = makeServices(auth, server({ consentComplete: true }));
    const engine = services.engine as FakeAudioEngine;
    engine.emitStatus({ captureState: 'capturing' });
    const r = await mount(services, <SettingsScreen />);
    await press(r.root, 'settings-sign-out');
    expect(auth.signOut).not.toHaveBeenCalled();
    expect(
      byTestId(r.root, 'settings-stop_recording_first').length,
    ).toBeGreaterThan(0);
    await press(r.root, 'settings-delete-account');
    expect(alert).not.toHaveBeenCalled();
  });

  it('reports a failed local wipe instead of hiding it', async () => {
    const auth = new TestAuth('a');
    const r = await mount(
      makeServices(auth, server({ consentComplete: true }), {
        localData: localData(async () => {
          throw new Error('disk');
        }),
      }),
      <SettingsScreen />,
    );
    await press(r.root, 'settings-sign-out');
    expect(auth.signOut).toHaveBeenCalled();
    expect(byTestId(r.root, 'settings-sign_out_failed').length).toBeGreaterThan(
      0,
    );
  });

  it('offers the privacy screen only where the platform supports it', async () => {
    const without = await mount(
      makeServices(new TestAuth('a'), server({ consentComplete: true })),
      <SettingsScreen />,
    );
    expect(byTestId(without.root, 'toggle-secure-screen')).toHaveLength(0);
    expect(texts(without.root)).toContain('not available on this device');
    const withStore = await mount(
      makeServices(new TestAuth('a'), server({ consentComplete: true }), {
        deviceSettings: memoryDeviceSettings(),
      }),
      <SettingsScreen />,
    );
    expect(
      byTestId(withStore.root, 'toggle-secure-screen').length,
    ).toBeGreaterThan(0);
  });
});

describe('recording alerts', () => {
  async function recording(services: Services) {
    return mount(
      services,
      <RecordingScreen
        navigation={{ navigate: jest.fn() } as never}
        route={{ key: 'r', name: 'Recording', params: { mode: 'specific' } }}
      />,
      { language: 'en' },
    );
  }

  it('keeps a banner visible while a capture gap is open', async () => {
    const services = makeServices(
      new TestAuth('a'),
      server({ consentComplete: true }),
    );
    const engine = services.engine as FakeAudioEngine;
    const r = await recording(services);
    await press(r.root, 'recording-start');
    const streamId = engine.status.streamId ?? '';
    await act(async () => {
      engine.emitStream({
        type: 'gap.opened',
        streamId,
        clientGapId: 'g1',
        reason: 'network_loss',
        startedAt: '2026-11-26T10:00:02Z',
      });
    });
    expect(byTestId(r.root, 'gap-banner').length).toBeGreaterThan(0);
    await act(async () => {
      engine.emitStream({
        type: 'gap.closed',
        streamId,
        clientGapId: 'g1',
        endedAt: '2026-11-26T10:00:05Z',
      });
    });
    expect(byTestId(r.root, 'gap-banner')).toHaveLength(0);
  });

  it('vibrates for an alert even before the capability check returns, and on errors', async () => {
    const vibrate = jest
      .spyOn(Vibration, 'vibrate')
      .mockImplementation(() => undefined);
    const services = makeServices(
      new TestAuth('a'),
      server({ consentComplete: true }),
    );
    const engine = services.engine as FakeAudioEngine;
    jest
      .spyOn(engine, 'getPlatformCapabilities')
      .mockImplementation(() => new Promise(() => undefined));
    jest
      .spyOn(engine, 'startCapture')
      .mockRejectedValue(new Error('not_in_foreground'));
    const r = await recording(services);
    await press(r.root, 'recording-start');
    expect(vibrate).toHaveBeenCalledWith(ALERT_VIBRATION);
  });
});

describe('accessible states', () => {
  it('announces selection as state, not as a tick character', async () => {
    const r = await mount(
      makeServices(new TestAuth(null)),
      <Button label="English" selected onPress={() => undefined} testID="b" />,
    );
    const [node] = r.root.findAll(
      n => n.props.testID === 'b' && n.props.accessibilityState,
    );
    expect(node.props.accessibilityLabel).toBe('English');
    expect(node.props.accessibilityState).toEqual({
      disabled: false,
      selected: true,
    });
  });

  it('keeps disabled buttons readable', async () => {
    const r = await mount(
      makeServices(new TestAuth(null)),
      <Button label="Start" disabled onPress={() => undefined} testID="d" />,
    );
    const label = r.root.findAll(
      n => (n.type as unknown) === Text && n.props.children === 'Start',
    );
    expect(label.length).toBeGreaterThan(0);
    for (const palette of [standard, highContrast]) {
      expect(
        contrastRatio(palette.textMuted, palette.surface),
      ).toBeGreaterThanOrEqual(palette === standard ? 4.5 : 7);
    }
  });

  it('meets 3:1 for control borders against backgrounds', () => {
    for (const palette of [standard, highContrast]) {
      expect(
        contrastRatio(palette.border, palette.background),
      ).toBeGreaterThanOrEqual(3);
      expect(
        contrastRatio(palette.border, palette.surface),
      ).toBeGreaterThanOrEqual(3);
    }
  });
});
