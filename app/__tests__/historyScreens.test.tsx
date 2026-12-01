import React from 'react';
import { Alert } from 'react-native';
import ReactTestRenderer, {
  act,
  type ReactTestInstance,
} from 'react-test-renderer';

import { ApiClient, type SyncPage } from '../src/api/client';
import type { AuthService, AuthState } from '../src/auth/AuthService';
import { FakeAudioEngine } from '../src/native/fakeEngine';
import {
  ConversationDetailScreen,
  HistoryScreen,
} from '../src/screens/HistoryScreens';
import { SettingsScreen } from '../src/screens/SettingsScreen';
import { AppProvider, type Services } from '../src/state/AppContext';
import { LocalStoreUnavailableError } from '../src/store/driver';
import { LocalData } from '../src/store/LocalData';
import { openTestDriver } from '../testing/sqlJsDriver';

jest.mock(
  'react-native-safe-area-context',
  () => jest.requireActual('react-native-safe-area-context/jest/mock').default,
);

const PAGE: SyncPage = {
  day_sessions: [],
  conversations: [
    {
      id: 'c-1',
      day_session_id: null,
      local_date: '2026-11-26',
      timezone: 'Asia/Kolkata',
      title: 'Doctor',
      source: 'specific',
      status: 'completed',
      language: 'en',
      started_at: '2026-11-26T04:30:00+00:00',
      ended_at: null,
      sync_rev: 1,
    },
  ],
  messages: [
    {
      id: 'm-1',
      conversation_id: 'c-1',
      stream_id: 's-1',
      original_text: 'take two tablets',
      edited_text: null,
      edited_at: null,
      language: 'en',
      started_at: '2026-11-26T04:30:01+00:00',
      ended_at: '2026-11-26T04:30:03+00:00',
      timestamp_source: 'provider_offsets',
      sync_rev: 2,
    },
  ],
  bookmarks: [],
  capture_gaps: [],
  tombstones: [],
  next_cursor: 2,
  has_more: false,
};

const signedIn: AuthService = {
  configured: true,
  current: (): AuthState => ({
    status: 'signed_in',
    user: { uid: 'u-1', displayName: null },
  }),
  subscribe(listener) {
    listener(this.current());
    return () => undefined;
  },
  getIdToken: async () => 't',
  signOut: jest.fn(async () => undefined),
};

/** Backend stub: first sync returns PAGE; writes answer per `mode`. */
function backend(mode: { offline: boolean; conflict: boolean }) {
  let served = false;
  const writes: string[] = [];
  const fetchImpl = async (url: string, init: RequestInit) => {
    if (mode.offline) {
      throw new TypeError('network');
    }
    const method = init.method ?? 'GET';
    const json = (status: number, body?: unknown) =>
      ({ ok: status < 400, status, json: async () => body } as Response);
    if (url.includes('/v1/sync/changes')) {
      const body = served
        ? { ...PAGE, conversations: [], messages: [], next_cursor: 2 }
        : PAGE;
      served = true;
      return json(200, body);
    }
    if (method === 'GET' && url.endsWith('/v1/me')) {
      // Read-only consent check made on sign-in (not a write).
      return json(200, {
        id: 'u-1',
        consents: { required: [], complete: true },
      });
    }
    writes.push(`${method} ${url.replace('https://api.test', '')}`);
    if (method === 'PATCH' && mode.conflict) {
      return json(409, {
        code: 'edit_conflict',
        current: { edited_text: 'take three tablets', sync_rev: 9 },
      });
    }
    if (method === 'PATCH') {
      const body = JSON.parse(String(init.body));
      return json(200, {
        ...PAGE.messages[0],
        edited_text: body.edited_text,
        sync_rev: 10,
      });
    }
    if (method === 'PUT') {
      return json(200, {
        id: 'b-1',
        message_id: 'm-1',
        note: null,
        sync_rev: 11,
      });
    }
    return json(204);
  };
  return { fetchImpl, writes };
}

async function render(
  screen: 'history' | 'detail' | 'settings',
  mode = { offline: false, conflict: false },
  openDriver: () => Promise<
    ReturnType<typeof openTestDriver> extends Promise<infer D> ? D : never
  > = openTestDriver,
) {
  const server = backend(mode);
  const api = new ApiClient({
    baseUrl: 'https://api.test',
    getToken: async () => 't',
    fetchImpl: server.fetchImpl as unknown as typeof fetch,
  });
  const destroyed = { count: 0 };
  const localData = new LocalData(api, openDriver, async () => {
    destroyed.count++;
  });
  const services: Services = {
    auth: signedIn,
    api,
    engine: new FakeAudioEngine(),
    streamUrl: 'wss://api.test/v1/stream',
    localData,
  };
  const navigate = jest.fn();
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  const element =
    screen === 'history' ? (
      <HistoryScreen
        navigation={{ navigate } as never}
        route={{ key: 'h', name: 'History' }}
      />
    ) : screen === 'detail' ? (
      <ConversationDetailScreen
        navigation={{ navigate } as never}
        route={{
          key: 'd',
          name: 'ConversationDetail',
          params: { conversationId: 'c-1', timezone: 'Asia/Kolkata' },
        }}
      />
    ) : (
      <SettingsScreen />
    );
  await act(async () => {
    renderer = ReactTestRenderer.create(
      <AppProvider services={services}>{element}</AppProvider>,
    );
  });
  activeLocalData = localData;
  await settle();
  return { root: renderer.root, server, localData, navigate, destroyed };
}

/** The store of the screen under test; settle() waits for it to finish opening. */
let activeLocalData: LocalData | null = null;

const tick = () =>
  act(async () => {
    await new Promise<void>(resolve => setTimeout(() => resolve(), 0));
  });

/**
 * Lets pending work finish. Opening the store does real asynchronous I/O (sql.js loads and
 * compiles its WebAssembly module), which can take longer than any fixed number of ticks on a
 * loaded machine, so wait for the store to leave 'opening' (bounded) instead of guessing.
 */
async function settle() {
  for (let i = 0; i < 5; i++) {
    await tick();
  }
  const deadline = Date.now() + 5000;
  while (activeLocalData?.state.status === 'opening') {
    if (Date.now() > deadline) {
      throw new Error('the local store did not finish opening within 5 s');
    }
    await act(async () => {
      await new Promise<void>(resolve => setTimeout(() => resolve(), 10));
    });
  }
  for (let i = 0; i < 5; i++) {
    await tick();
  }
}

const texts = (root: ReactTestInstance) =>
  root
    .findAll(n => (n.type as unknown) === 'Text')
    .map(n => n.children.filter(c => typeof c === 'string').join(''))
    .join('|');

const byId = (root: ReactTestInstance, id: string) =>
  root.findAll(n => n.props.testID === id);

async function press(root: ReactTestInstance, id: string) {
  const [node] = root.findAll(
    n => n.props.testID === id && typeof n.props.onPress === 'function',
  );
  if (!node) {
    throw new Error(`no pressable ${id}`);
  }
  await act(async () => {
    node.props.onPress();
  });
  await settle();
}

async function type(root: ReactTestInstance, id: string, value: string) {
  const [node] = root.findAll(
    n => n.props.testID === id && typeof n.props.onChangeText === 'function',
  );
  await act(async () => {
    node.props.onChangeText(value);
  });
  await settle();
}

describe('History from the encrypted local store', () => {
  it('syncs and lists conversations by day, and searches offline', async () => {
    const { root } = await render('history');
    expect(texts(root)).toContain('2026-11-26');
    expect(texts(root)).toContain('Doctor');
    await type(root, 'history-search', 'TABLETS');
    expect(byId(root, 'search-results').length).toBeGreaterThan(0);
    expect(texts(root)).toContain('1 results');
  });

  it('runs online-only, with an explanation, when the store cannot be encrypted', async () => {
    const { root } = await render('history', undefined, async () => {
      throw new LocalStoreUnavailableError('sqlcipher_missing');
    });
    expect(byId(root, 'store-unavailable').length).toBeGreaterThan(0);
  });

  it('discards an unreadable store and starts again, telling the user', async () => {
    let attempts = 0;
    const { root, destroyed } = await render('history', undefined, async () => {
      attempts++;
      if (attempts === 1) {
        throw new LocalStoreUnavailableError('unreadable');
      }
      return openTestDriver();
    });
    expect(destroyed.count).toBe(1);
    expect(texts(root)).toContain('could not be read and were removed');
  });
});

describe('Conversation detail editing', () => {
  it('edits, keeps the original visible, syncs and reverts', async () => {
    const { root, server } = await render('detail');
    expect(texts(root)).toContain('take two tablets');
    await press(root, 'edit-m-1');
    await type(root, 'edit-input-m-1', 'take two tablets daily');
    await press(root, 'edit-save-m-1');
    expect(texts(root)).toContain('take two tablets daily');
    expect(texts(root)).toContain('Original: take two tablets');
    expect(server.writes).toEqual(['PATCH /v1/transcript-messages/m-1']);
    await press(root, 'revert-m-1');
    expect(texts(root)).not.toContain('Original:');
  });

  it('queues edits offline and shows them as not yet synced', async () => {
    const mode = { offline: false, conflict: false };
    const { root, server } = await render('detail', mode);
    mode.offline = true;
    await press(root, 'bookmark-m-1');
    expect(texts(root)).toContain('Bookmarked');
    expect(texts(root)).toContain('not yet synced');
    expect(server.writes).toEqual([]);
  });

  it('shows a conflict with both versions and lets the user choose', async () => {
    const { root } = await render('detail', { offline: false, conflict: true });
    await press(root, 'edit-m-1');
    await type(root, 'edit-input-m-1', 'take one tablet');
    await press(root, 'edit-save-m-1');
    expect(byId(root, 'conflict-panel').length).toBeGreaterThan(0);
    expect(texts(root)).toContain('Your version: take one tablet');
    expect(texts(root)).toContain('Other version: take three tablets');
    await press(root, 'conflict-use-theirs');
    expect(byId(root, 'conflict-panel').length).toBe(0);
    expect(texts(root)).toContain('take three tablets');
  });

  it('renames a conversation', async () => {
    const { root, server } = await render('detail');
    await press(root, 'rename');
    await type(root, 'rename-input', 'Clinic visit');
    await press(root, 'rename-save');
    expect(texts(root)).toContain('Clinic visit');
    expect(server.writes).toContain('PATCH /v1/conversations/c-1');
  });
});

describe('Sign-out', () => {
  it('warns about unsynced edits before wiping the store', async () => {
    const alert = jest
      .spyOn(Alert, 'alert')
      .mockImplementation(() => undefined);
    const mode = { offline: true, conflict: false };
    const { root, localData } = await render('settings', mode);
    const state = localData.state;
    if (state.status !== 'ready') {
      throw new Error('store not ready');
    }
    await state.store.applyPage(PAGE);
    await state.store.editMessage('m-1', 'unsynced');
    await press(root, 'settings-sign-out');
    expect(alert).toHaveBeenCalled();
    expect(signedIn.signOut).not.toHaveBeenCalled();
    const buttons = alert.mock.calls[0][2] ?? [];
    await act(async () => {
      buttons[1].onPress?.();
    });
    await settle();
    expect(signedIn.signOut).toHaveBeenCalled();
    expect(localData.state.status).toBe('closed');
    alert.mockRestore();
  });
});
