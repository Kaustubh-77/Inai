import { ApiClient, type SyncMessage, type SyncPage } from '../src/api/client';
import { LocalStore } from '../src/store/LocalStore';
import { migrate, SCHEMA_VERSION } from '../src/store/schema';
import { SyncEngine } from '../src/sync/SyncEngine';
import { openTestDriver } from '../testing/sqlJsDriver';

// --- fixtures -------------------------------------------------------------------------------

const DAY = 'd-1';
const C1 = 'c-1';
const C2 = 'c-2';
const M1 = 'm-1';
const M2 = 'm-2';

function message(over: Partial<SyncMessage> = {}): SyncMessage {
  return {
    id: M1,
    conversation_id: C1,
    stream_id: 's-1',
    original_text: 'hello from the meeting',
    edited_text: null,
    edited_at: null,
    language: 'en',
    started_at: '2026-11-26T04:30:00+00:00',
    ended_at: '2026-11-26T04:30:02+00:00',
    timestamp_source: 'provider_offsets',
    sync_rev: 5,
    ...over,
  };
}

function page(over: Partial<SyncPage> = {}): SyncPage {
  return {
    day_sessions: [],
    conversations: [],
    messages: [],
    bookmarks: [],
    capture_gaps: [],
    tombstones: [],
    next_cursor: 10,
    has_more: false,
    ...over,
  };
}

const FIRST_PAGE = page({
  day_sessions: [
    {
      id: DAY,
      local_date: '2026-11-26',
      timezone: 'Asia/Kolkata',
      status: 'completed',
      started_at: '2026-11-26T03:00:00+00:00',
      ended_at: null,
      sync_rev: 1,
    },
  ],
  conversations: [
    {
      id: C1,
      day_session_id: DAY,
      local_date: '2026-11-26',
      timezone: 'Asia/Kolkata',
      title: null,
      source: 'auto_segment',
      status: 'completed',
      language: 'en',
      started_at: '2026-11-26T04:30:00+00:00',
      ended_at: null,
      sync_rev: 2,
    },
    {
      id: C2,
      day_session_id: null,
      local_date: '2026-11-25',
      timezone: 'Asia/Kolkata',
      title: 'Doctor',
      source: 'specific',
      status: 'completed',
      language: 'ta',
      started_at: '2026-11-25T10:00:00+00:00',
      ended_at: null,
      sync_rev: 3,
    },
  ],
  messages: [
    message(),
    message({
      id: M2,
      conversation_id: C2,
      original_text: 'வணக்கம் மருத்துவர்',
      language: 'ta',
      started_at: '2026-11-25T10:00:01+00:00',
      sync_rev: 6,
    }),
  ],
  capture_gaps: [
    {
      id: 'g-1',
      conversation_id: C1,
      day_session_id: DAY,
      stream_id: 's-1',
      reason: 'network_loss',
      started_at: '2026-11-26T04:31:00+00:00',
      start_estimated: false,
      ended_at: '2026-11-26T04:31:20+00:00',
      end_estimated: true,
      sync_rev: 7,
    },
  ],
  next_cursor: 7,
});

/** Scripted backend applying the server's compare-and-set rules. */
class FakeServer {
  pages: SyncPage[] = [];
  messages = new Map<string, SyncMessage>([[M1, message()]]);
  titles = new Map<string, string | null>([[C1, null]]);
  bookmarks = new Set<string>();
  requests: Array<{
    method: string;
    path: string;
    key?: string;
    body?: unknown;
  }> = [];
  offline = false;
  status401 = false;
  expireCursorBelow = 0;
  /** Fails the full download (cursor 0) with 503. */
  failFullDownload = false;
  /** Answers every message edit with this status (for example 422 or 429). */
  editStatus: number | null = null;
  rev = 100;
  /** Runs before a request is handled (simulates the user acting while it is in flight). */
  beforeRequest: ((method: string) => Promise<void>) | null = null;

  fetch = async (url: string, init: RequestInit): Promise<Response> => {
    if (this.offline) {
      throw new TypeError('network');
    }
    const path = url.replace('https://api.test', '');
    const method = init.method ?? 'GET';
    await this.beforeRequest?.(method);
    const headers = init.headers as Record<string, string>;
    const body =
      typeof init.body === 'string' ? JSON.parse(init.body) : undefined;
    this.requests.push({ method, path, key: headers['Idempotency-Key'], body });
    const reply = (status: number, json?: unknown) =>
      ({
        ok: status < 400,
        status,
        json: () => Promise.resolve(json),
      } as Response);
    if (this.status401) {
      return reply(401, { code: 'unauthenticated' });
    }
    let m = path.match(/^\/v1\/sync\/changes\?cursor=(\d+)$/);
    if (m) {
      const cursor = Number(m[1]);
      if (cursor !== 0 && cursor < this.expireCursorBelow) {
        return reply(410, { code: 'cursor_expired' });
      }
      if (cursor === 0 && this.failFullDownload) {
        return reply(503, { code: 'unavailable' });
      }
      return reply(200, this.pages.shift() ?? page({ next_cursor: cursor }));
    }
    m = path.match(/^\/v1\/transcript-messages\/([^/]+)$/);
    if (m && method === 'PATCH' && this.editStatus !== null) {
      return reply(this.editStatus, { code: `status_${this.editStatus}` });
    }
    m = path.match(/^\/v1\/transcript-messages\/([^/]+)$/);
    if (m && method === 'PATCH') {
      const row = this.messages.get(m[1]);
      if (!row) {
        return reply(404, { code: 'not_found' });
      }
      if (row.edited_text !== body.edited_text) {
        if (row.edited_text !== body.expected_edited_text) {
          return reply(409, {
            code: 'edit_conflict',
            current: {
              edited_text: row.edited_text,
              original_text: row.original_text,
              sync_rev: row.sync_rev,
            },
          });
        }
        row.edited_text = body.edited_text;
        row.sync_rev = ++this.rev;
      }
      return reply(200, row);
    }
    m = path.match(/^\/v1\/conversations\/([^/]+)$/);
    if (m && method === 'PATCH') {
      const current = this.titles.get(m[1]) ?? null;
      if (current !== body.title && current !== body.expected_title) {
        return reply(409, {
          code: 'rename_conflict',
          current: { title: current },
        });
      }
      this.titles.set(m[1], body.title);
      return reply(200, {
        ...FIRST_PAGE.conversations[0],
        id: m[1],
        title: body.title,
        sync_rev: ++this.rev,
      });
    }
    m = path.match(/^\/v1\/transcript-messages\/([^/]+)\/bookmark$/);
    if (m && method === 'PUT') {
      this.bookmarks.add(m[1]);
      return reply(200, {
        id: `b-${m[1]}`,
        message_id: m[1],
        note: null,
        sync_rev: ++this.rev,
      });
    }
    if (m && method === 'DELETE') {
      this.bookmarks.delete(m[1]);
      return reply(204);
    }
    return reply(404, { code: 'not_found' });
  };
}

async function setup(owner = 'user-a') {
  const driver = await openTestDriver();
  const store = await LocalStore.open(driver, owner);
  const server = new FakeServer();
  const api = new ApiClient({
    baseUrl: 'https://api.test',
    getToken: async () => 't',
    fetchImpl: server.fetch as unknown as typeof fetch,
  });
  const sync = new SyncEngine(store, api);
  await store.applyPage(FIRST_PAGE);
  return { driver, store, server, sync };
}

// --- schema -------------------------------------------------------------------------------

describe('local store schema', () => {
  it('migrates forward once and refuses a newer schema', async () => {
    const driver = await openTestDriver();
    expect(await migrate(driver)).toBe(SCHEMA_VERSION);
    expect(await migrate(driver)).toBe(SCHEMA_VERSION);
    const [row] = await driver.query('PRAGMA user_version');
    expect(Number(row.user_version)).toBe(SCHEMA_VERSION);
    await driver.run(`PRAGMA user_version = ${SCHEMA_VERSION + 1}`);
    await expect(migrate(driver)).rejects.toThrow('local_store_newer_than_app');
  });

  it('keeps original_text immutable', async () => {
    const { driver } = await setup();
    await expect(
      driver.run("UPDATE messages SET original_text = 'changed' WHERE id = ?", [
        M1,
      ]),
    ).rejects.toThrow('original_text is immutable');
  });

  it('has no column that could hold audio or tokens', async () => {
    const { driver } = await setup();
    const columns = await driver.query(
      "SELECT name FROM pragma_table_info('messages') UNION SELECT name FROM pragma_table_info('pending_ops') UNION SELECT key FROM meta",
    );
    const names = columns.map(c => String(c.name));
    expect(names.some(n => /audio|token|key_|secret|pcm/i.test(n))).toBe(false);
  });

  it('wipes the store when a different account opens it', async () => {
    const driver = await openTestDriver();
    const a = await LocalStore.open(driver, 'user-a');
    await a.applyPage(FIRST_PAGE);
    await a.editMessage(M1, 'mine');
    const b = await LocalStore.open(driver, 'user-b');
    expect(await b.history()).toEqual([]);
    expect(await b.unsyncedCount()).toBe(0);
  });
});

// --- reading ------------------------------------------------------------------------------

describe('offline reading', () => {
  it('groups history by local date with day sessions and standalone conversations', async () => {
    const { store } = await setup();
    const days = await store.history();
    expect(days.map(d => d.local_date)).toEqual(['2026-11-26', '2026-11-25']);
    expect(days[0].day_sessions[0].conversations.map(c => c.id)).toEqual([C1]);
    expect(days[0].conversations).toEqual([]);
    expect(days[1].conversations.map(c => c.title)).toEqual(['Doctor']);
    expect(days[1].conversations[0].message_count).toBe(1);
  });

  it('shows messages and capture gaps of a conversation', async () => {
    const { store } = await setup();
    const detail = await store.conversation(C1);
    expect(detail?.messages.map(m => m.text)).toEqual([
      'hello from the meeting',
    ]);
    expect(detail?.gaps.map(g => g.reason)).toEqual(['network_loss']);
    expect(await store.conversation('missing')).toBeNull();
  });

  it('applies tombstones', async () => {
    const { store } = await setup();
    await store.applyPage(
      page({
        tombstones: [
          {
            entity_type: 'conversation',
            entity_id: C2,
            merged_into_id: null,
            sync_rev: 11,
          },
          {
            entity_type: 'message',
            entity_id: M2,
            merged_into_id: null,
            sync_rev: 12,
          },
        ],
        next_cursor: 12,
      }),
    );
    expect((await store.history()).map(d => d.local_date)).toEqual([
      '2026-11-26',
    ]);
    expect(await store.cursor()).toBe(12);
  });

  it('searches Tamil text offline with the shared normalisation', async () => {
    const { store } = await setup();
    // Decomposed input (NFD) still matches the composed stored text.
    const hits = await store.search('மருத்துவர்'.normalize('NFD'));
    expect(hits.map(h => h.messageId)).toEqual([M2]);
    expect(await store.search('   ')).toEqual([]);
    expect(await store.search('%')).toEqual([]);
  });
});

// --- offline edits ------------------------------------------------------------------------

describe('offline edits', () => {
  it('queues an edit, shows it, keeps the original, and a pull does not overwrite it', async () => {
    const { store } = await setup();
    await store.editMessage(M1, 'hello from the meeting room');
    let m = (await store.conversation(C1))!.messages[0];
    expect(m).toMatchObject({
      text: 'hello from the meeting room',
      originalText: 'hello from the meeting',
      edited: true,
      pending: true,
    });
    await store.applyPage(page({ messages: [message({ sync_rev: 9 })] }));
    m = (await store.conversation(C1))!.messages[0];
    expect(m.text).toBe('hello from the meeting room');
    expect((await store.search('meeting room')).length).toBe(1);
  });

  it('coalesces repeated edits into one operation with the original base', async () => {
    const { store } = await setup();
    await store.editMessage(M1, 'first');
    await store.editMessage(M1, 'second');
    const ops = await store.pendingOps();
    expect(ops).toHaveLength(1);
    expect(ops[0]).toMatchObject({ value: 'second', expected: null });
    // Editing back to the server value cancels the queued edit.
    await store.editMessage(M1, null);
    expect(await store.unsyncedCount()).toBe(0);
  });

  it('pushes edits with idempotency keys and stores the server result', async () => {
    const { store, server, sync } = await setup();
    await store.editMessage(M1, 'corrected');
    await store.renameConversation(C1, 'Standup');
    await store.setBookmark(M1, true);
    const outcome = await sync.sync();
    expect(outcome).toEqual({
      status: 'synced',
      pushed: 3,
      conflicts: 0,
      dropped: 0,
    });
    const writes = server.requests.filter(r => r.method !== 'GET');
    expect(writes.map(r => r.method)).toEqual(['PATCH', 'PATCH', 'PUT']);
    expect(writes.every(r => typeof r.key === 'string')).toBe(true);
    expect(writes[0].body).toEqual({
      edited_text: 'corrected',
      expected_edited_text: null,
    });
    expect(await store.unsyncedCount()).toBe(0);
    const detail = (await store.conversation(C1))!;
    expect(detail.messages[0]).toMatchObject({
      text: 'corrected',
      serverEditedText: 'corrected',
      originalText: 'hello from the meeting',
      bookmarked: true,
      pending: false,
    });
    expect(detail.title).toBe('Standup');
  });

  it('reverts to the original text', async () => {
    const { store, server, sync } = await setup();
    await store.editMessage(M1, 'corrected');
    await sync.sync();
    await store.editMessage(M1, null);
    await sync.sync();
    expect(server.messages.get(M1)?.edited_text).toBeNull();
    const m = (await store.conversation(C1))!.messages[0];
    expect(m).toMatchObject({ text: 'hello from the meeting', edited: false });
  });

  it('surfaces a conflict and never overwrites the other edit silently', async () => {
    const { store, server, sync } = await setup();
    await store.editMessage(M1, 'my version');
    server.messages.get(M1)!.edited_text = 'their version';
    const outcome = await sync.sync();
    expect(outcome).toMatchObject({ status: 'synced', conflicts: 1 });
    expect(server.messages.get(M1)?.edited_text).toBe('their version');
    const m = (await store.conversation(C1))!.messages[0];
    expect(m.conflict).toMatchObject({
      state: 'conflict',
      value: 'my version',
      conflict: { serverValue: 'their version' },
    });
    await expect(store.editMessage(M1, 'again')).rejects.toThrow(
      'resolve_conflict_first',
    );
  });

  it('keep mine re-sends on top of the server value', async () => {
    const { store, server, sync } = await setup();
    await store.editMessage(M1, 'my version');
    server.messages.get(M1)!.edited_text = 'their version';
    await sync.sync();
    const [op] = await store.pendingOps();
    await store.resolveConflict(op.id, 'keep_mine');
    await sync.sync();
    expect(server.messages.get(M1)?.edited_text).toBe('my version');
    expect(await store.unsyncedCount()).toBe(0);
  });

  it('use theirs discards the local edit', async () => {
    const { store, server, sync } = await setup();
    await store.editMessage(M1, 'my version');
    server.messages.get(M1)!.edited_text = 'their version';
    await sync.sync();
    const [op] = await store.pendingOps();
    await store.resolveConflict(op.id, 'use_server');
    expect(await store.unsyncedCount()).toBe(0);
    expect((await store.conversation(C1))!.messages[0].text).toBe(
      'their version',
    );
  });

  it('keeps queued operations when offline or unauthenticated', async () => {
    const { store, server, sync } = await setup();
    await store.editMessage(M1, 'queued');
    server.offline = true;
    expect(await sync.sync()).toEqual({ status: 'offline' });
    server.offline = false;
    server.status401 = true;
    expect(await sync.sync()).toEqual({ status: 'unauthenticated' });
    expect(await store.unsyncedCount()).toBe(1);
    server.status401 = false;
    await sync.sync();
    expect(server.messages.get(M1)?.edited_text).toBe('queued');
  });

  it('drops an edit for a message deleted on the server', async () => {
    const { store, server, sync } = await setup();
    await store.editMessage(M1, 'too late');
    server.messages.delete(M1);
    expect(await sync.sync()).toMatchObject({ dropped: 1 });
    expect(await store.unsyncedCount()).toBe(0);
  });

  it('an edit made while another is being sent builds on it', async () => {
    const { store, sync, server } = await setup();
    await store.editMessage(M1, 'first');
    let edited = false;
    server.beforeRequest = async method => {
      if (!edited && method === 'PATCH') {
        edited = true;
        await store.editMessage(M1, 'second');
      }
    };
    await sync.sync();
    const [op] = await store.pendingOps();
    expect(op).toMatchObject({ value: 'second', expected: 'first' });
    await sync.sync();
    expect(server.messages.get(M1)?.edited_text).toBe('second');
  });

  it('queues only the final bookmark state', async () => {
    const { store, server, sync } = await setup();
    await store.setBookmark(M1, true);
    await store.setBookmark(M1, false);
    expect(await store.unsyncedCount()).toBe(0);
    await store.setBookmark(M1, true);
    await sync.sync();
    expect(server.bookmarks.has(M1)).toBe(true);
    await store.setBookmark(M1, false);
    await sync.sync();
    expect(server.bookmarks.has(M1)).toBe(false);
    expect((await store.conversation(C1))!.messages[0].bookmarked).toBe(false);
  });
});

// --- pull -----------------------------------------------------------------------------------

describe('pull', () => {
  it('follows pages and stores the cursor', async () => {
    const { store, server, sync } = await setup();
    server.pages = [
      page({
        messages: [message({ edited_text: 'server fix', sync_rev: 20 })],
        next_cursor: 20,
        has_more: true,
      }),
      page({ next_cursor: 21 }),
    ];
    await sync.sync();
    expect(await store.cursor()).toBe(21);
    expect((await store.conversation(C1))!.messages[0].text).toBe('server fix');
    const pulls = server.requests.filter(r => r.method === 'GET');
    expect(pulls.map(r => r.path)).toEqual([
      '/v1/sync/changes?cursor=7',
      '/v1/sync/changes?cursor=20',
    ]);
  });

  it('downloads everything again when the cursor expired, keeping queued edits', async () => {
    const { store, server, sync } = await setup();
    await store.editMessage(M1, 'unsent');
    server.messages.get(M1)!.edited_text = 'other'; // the edit stays queued as a conflict
    server.expireCursorBelow = 50;
    server.pages = [FIRST_PAGE];
    await sync.sync();
    const paths = server.requests
      .filter(r => r.method === 'GET')
      .map(r => r.path);
    expect(paths).toEqual([
      '/v1/sync/changes?cursor=7',
      '/v1/sync/changes?cursor=0',
    ]);
    expect((await store.history()).length).toBe(2);
    expect(await store.pendingOps()).toEqual([
      expect.objectContaining({
        entityId: M1,
        value: 'unsent',
        state: 'conflict',
      }),
    ]);
  });

  it('keeps the offline cache when the full download fails after cursor_expired', async () => {
    const { store, server, sync } = await setup();
    server.expireCursorBelow = 50;
    server.failFullDownload = true;
    expect(await sync.sync()).toEqual({ status: 'error' });
    // Nothing was cleared: the previously synchronised transcripts are still readable offline.
    expect((await store.history()).length).toBe(2);
    expect((await store.conversation(C1))!.messages).toHaveLength(1);
    expect(await store.cursor()).toBe(7);
  });
});

describe('integration fixes (Prompt 16)', () => {
  it('does not send a queued edit that was replaced before it was sent', async () => {
    const { store, server, sync } = await setup();
    await store.renameConversation(C1, 'Doctor visit'); // sent first
    await store.editMessage(M1, 'first');
    let edited = false;
    server.beforeRequest = async method => {
      if (!edited && method === 'PATCH') {
        edited = true;
        // While the rename is being sent, the user changes the queued (unsent) edit.
        await store.editMessage(M1, 'second');
      }
    };
    await sync.sync();
    await sync.sync();
    const sentEdits = server.requests
      .filter(r => r.path.startsWith('/v1/transcript-messages/'))
      .map(r => (r.body as { edited_text: string | null }).edited_text);
    expect(sentEdits).toEqual(['second']); // the replaced 'first' was never sent
    expect(server.messages.get(M1)?.edited_text).toBe('second');
    expect(await store.pendingOps()).toEqual([]);
  });

  it('"use the other version" on a rejected edit keeps the server correction', async () => {
    const { store, server, sync } = await setup();
    await store.applyPage(
      page({
        messages: [message({ edited_text: 'server fix', sync_rev: 20 })],
        next_cursor: 20,
      }),
    );
    await store.editMessage(M1, 'mine');
    server.editStatus = 422;
    await sync.sync();
    const [op] = await store.pendingOps();
    expect(op.state).toBe('rejected');
    await store.resolveConflict(op.id, 'use_server');
    const m = (await store.conversation(C1))!.messages[0];
    expect(m.text).toBe('server fix'); // not blanked back to the original
    expect(m.serverEditedText).toBe('server fix');
  });

  it('"keep mine" on a rejected edit retries on the same base', async () => {
    const { store, server, sync } = await setup();
    await store.editMessage(M1, 'mine');
    server.editStatus = 422;
    await sync.sync();
    const [rejected] = await store.pendingOps();
    server.editStatus = null;
    await store.resolveConflict(rejected.id, 'keep_mine');
    expect((await store.pendingOps())[0]).toMatchObject({
      state: 'pending',
      expected: null,
    });
    await sync.sync();
    expect(server.messages.get(M1)?.edited_text).toBe('mine');
  });

  it.each([408, 429])(
    'keeps an edit queued on a transient %i',
    async status => {
      const { store, server, sync } = await setup();
      await store.editMessage(M1, 'mine');
      server.editStatus = status;
      expect(await sync.sync()).toEqual({ status: 'error' });
      expect((await store.pendingOps())[0].state).toBe('pending');
    },
  );
});

describe('stopping sync before a wipe', () => {
  it('writes nothing to the store after stop, even for a request in flight', async () => {
    const { store, server, sync } = await setup();
    await store.editMessage(M1, 'hello from the meeting room');
    server.beforeRequest = async () => {
      void sync.stop(); // sign-out starts while the edit is being sent
    };
    expect(await sync.sync()).toEqual({ status: 'stopped' });
    // The server reply was not applied: the edit stays queued locally, and no pull ran.
    expect((await store.pendingOps()).map(op => op.state)).toEqual(['pending']);
    expect(
      server.requests.some(r => r.path.startsWith('/v1/sync/changes')),
    ).toBe(false);
    const before = server.requests.length;
    expect(await sync.sync()).toEqual({ status: 'stopped' });
    expect(server.requests.length).toBe(before);
  });
});
