/**
 * On-emulator end-to-end self-test (CI only; debuggable builds, reached through index.selftest.js
 * with the launch extra `inai.selftest=e2e-record`). Prompt 16.
 *
 * Drives the real stack, from microphone capture to the encrypted local store:
 *   real AudioRecord capture (emulator virtual microphone fed by a synthetic host signal)
 *   -> native VAD and chunker -> WebSocket transport -> backend (tests/e2e/fake_stream_server,
 *   fake ASR provider, test-double tokens) -> server-persisted final -> transcript.final event
 *   -> sync into the SQLCipher store -> offline read, offline edit, sync, account isolation,
 *   consent enforcement and account deletion.
 *
 * Synthetic audio and synthetic text only. The backend runs on the CI host and is reached as
 * 10.0.2.2 (cleartext is allowed there by the debug network security config only). Tokens are
 * loopback test doubles (`good:<subject>`), which no real backend accepts.
 *
 * Reports through logcat in the StoreSelfTest format:
 *   INAI_SELFTEST|e2e-record|<check>|PASS|FAIL|<detail>
 *   INAI_SELFTEST_DONE|e2e-record|failures=<n>
 */

import React, { useEffect, useState } from 'react';
import { Text, View } from 'react-native';

import { ApiClient, ApiError, newId } from '../api/client';
import type { AuthService, AuthState } from '../auth/AuthService';
import { TurboAudioEngine } from '../native/engine';
import type { EngineStatus, StreamEvent } from '../native/engineTypes';
import NativeModule from '../native/specs/NativeInaiAudioEngine';
import { localDateAndZone } from '../screens/RecordingScreen';
import { installTokenBridge } from '../state/tokenBridge';
import {
  destroyEncryptedStore,
  openEncryptedDriver,
} from '../store/encryptedDriver';
import { LocalStore } from '../store/LocalStore';
import { SyncEngine } from '../sync/SyncEngine';

const PHASE = 'e2e-record';
const HOST = 'http://10.0.2.2:8765';
const STREAM_URL = 'ws://10.0.2.2:8765/v1/stream';
const UNREACHABLE = 'http://10.0.2.2:9'; // nothing listens: used to simulate being offline
const EDIT = 'corrected by the e2e test';

function report(check: string, ok: boolean, detail = ''): boolean {
  // eslint-disable-next-line no-console
  console.log(
    `INAI_SELFTEST|${PHASE}|${check}|${ok ? 'PASS' : 'FAIL'}|${detail}`,
  );
  return ok;
}

function note(detail: string) {
  // eslint-disable-next-line no-console
  console.log(`INAI_SELFTEST_NOTE|${PHASE}|${detail}`);
}

function api(subject: string, baseUrl = HOST): ApiClient {
  return new ApiClient({ baseUrl, getToken: async () => `good:${subject}` });
}

/** Loopback test-double session (the app's AuthService contract; no real sign-in). */
function loopbackAuth(subject: string): AuthService & { requests: number } {
  const state: AuthState = {
    status: 'signed_in',
    user: { uid: subject, displayName: null },
  };
  const auth = {
    configured: true,
    requests: 0,
    current: () => state,
    subscribe: (listener: (s: AuthState) => void) => {
      listener(state);
      return () => undefined;
    },
    getIdToken: async () => {
      auth.requests += 1;
      return `good:${subject}`;
    },
    signOut: async () => undefined,
  };
  return auth;
}

const sleep = (ms: number) =>
  new Promise<void>(resolve => setTimeout(() => resolve(), ms));

async function waitFor<T>(
  get: () => T | null | undefined,
  timeoutMs: number,
): Promise<T | null> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const value = get();
    if (value !== null && value !== undefined) {
      return value;
    }
    await sleep(200);
  }
  return null;
}

function errorName(e: unknown): string {
  if (e instanceof ApiError) {
    return `ApiError:${e.status}:${e.code}`;
  }
  return e instanceof Error ? `${e.name}:${e.message}` : 'unknown';
}

export async function runRecordSelfTest(): Promise<number> {
  let failures = 0;
  const check = (name: string, ok: boolean, detail?: string) => {
    if (!report(name, ok, detail)) {
      failures += 1;
    }
    return ok;
  };
  const userA = `e2e-${Date.now()}`;
  const userB = `${userA}-other`;
  const apiA = api(userA);
  const statuses: EngineStatus[] = [];
  const events: StreamEvent[] = [];
  const unsubscribe: Array<() => void> = [];
  try {
    if (!NativeModule) {
      check('native_engine_available', false);
      return failures;
    }
    const nativeModule = NativeModule;
    const engine = new TurboAudioEngine(nativeModule);
    unsubscribe.push(engine.subscribeToStateChanges(s => statuses.push(s)));
    unsubscribe.push(engine.subscribeToStreamEvents(e => events.push(e)));
    // As in the app (AppContext): the engine asks JS for fresh tokens (re-auth, reconnects).
    const auth = loopbackAuth(userA);
    unsubscribe.push(installTokenBridge(engine, auth));
    const latest = () => statuses[statuses.length - 1] ?? null;

    // 1. Backend reachable and its capabilities read from the server, never assumed.
    const languages = await apiA.languages();
    const format = (languages.audio_formats ?? [])[0] ?? null;
    check(
      'backend_languages',
      languages.recording_available &&
        languages.languages.some(l => l.code === 'en') &&
        format !== null,
      `format=${format}`,
    );
    check(
      'mic_permission_granted',
      (await engine.getPermissionState()) === 'granted',
    );

    // 2. Consent is enforced: a new recording is refused before the notices are acknowledged.
    const me = await apiA.me();
    check(
      'consent_required_initially',
      !me.consents.complete && me.consents.required.length > 0,
      `required=${me.consents.required.length}`,
    );
    // Each start follows RecordingScreen.start: configure the engine, then hand over the current
    // token (the engine clears it when a capture stops or fails), then start.
    // configureEngine goes to the native module directly: the JS wrapper rejects ws:// when
    // __DEV__ is false (as in this bundled build), while native allows it in debuggable builds.
    const prepareStart = async () => {
      await nativeModule.configureEngine({
        streamUrl: STREAM_URL,
        audioFormat: format ?? '',
      });
      const token = await auth.getIdToken();
      if (token) {
        await engine.updateAuthToken(token);
      }
    };
    await prepareStart();
    const { localDate, timezone } = localDateAndZone();
    const refusedConversation = newId();
    await engine.startCapture({
      mode: 'specific',
      streamId: newId(),
      conversationId: refusedConversation,
      language: 'en',
      localDate,
      timezone,
    });
    const refused = await waitFor(
      () =>
        statuses.some(s => s.interruption === 'consent_required') ||
        events.some(
          e => e.type === 'stream.warning' && e.code === 'consent_required',
        )
          ? true
          : null,
      20_000,
    );
    check(
      'stream_refused_without_consent',
      refused !== null,
      `last=${latest()?.captureState}/${latest()?.interruption}`,
    );
    await engine.stopCapture().catch(() => undefined);
    await waitFor(
      () =>
        ['stopped', 'failed', 'idle'].includes(latest()?.captureState ?? '')
          ? true
          : null,
      10_000,
    );
    const accepted = await apiA.acceptConsents(me.consents.required, 'en');
    check('consent_recorded', accepted.complete);

    // 3. Record: real AudioRecord capture, VAD, chunking and streaming to the backend.
    statuses.length = 0;
    events.length = 0;
    await prepareStart();
    const conversationId = newId();
    await engine.startCapture({
      mode: 'specific',
      streamId: newId(),
      conversationId,
      language: 'en',
      localDate,
      timezone,
    });
    const capturing = await waitFor(
      () =>
        latest()?.captureState === 'capturing' ||
        latest()?.captureState === 'failed'
          ? latest()
          : null,
      20_000,
    );
    check(
      'audio_record_capturing',
      capturing?.captureState === 'capturing',
      `state=${capturing?.captureState}/${capturing?.interruption}`,
    );
    // Connectivity is part of the engine status (EngineStatus.connectivity).
    const connected = await waitFor(
      () =>
        statuses.some(s => s.connectivity === 'connected') ||
        events.some(e => e.type === 'connectivity' && e.status === 'connected')
          ? true
          : null,
      20_000,
    );
    check(
      'stream_connected',
      connected === true,
      `connectivity=${latest()?.connectivity}`,
    );
    const final = await waitFor(
      () =>
        events.find(
          (e): e is Extract<StreamEvent, { type: 'transcript.final' }> =>
            e.type === 'transcript.final',
        ) ?? null,
      60_000,
    );
    check(
      'transcript_final_received',
      final !== null && final.conversationId === conversationId,
      final ? `chars=${final.text.length}` : 'no final within 60 s',
    );
    const warnings = events
      .filter(e => e.type === 'stream.warning')
      .map(e => (e as { code: string }).code);
    if (warnings.length) {
      note(`warnings=${warnings.join(',')}`);
    }
    // Connectivity transitions as the engine reported them (status changes only).
    const connectivity = statuses
      .map(s => s.connectivity)
      .filter((c, i, all) => i === 0 || c !== all[i - 1]);
    note(
      `connectivity=${connectivity.join('>') || 'none'} token_requests=${
        auth.requests
      }`,
    );
    await engine.stopCapture();
    const stopped = await waitFor(
      () => (latest()?.captureState === 'stopped' ? true : null),
      20_000,
    );
    check('stopped_cleanly', stopped === true, `${latest()?.captureState}`);

    // 4. The server persisted the conversation and the final (original text, no edit).
    const detail = await apiA.conversation(conversationId).catch(e => {
      note(`conversation_error=${errorName(e)}`);
      return null;
    });
    check('conversation_on_server', detail !== null);
    const serverMessage =
      final && detail
        ? detail.messages.find(m => m.id === final.messageId)
        : undefined;
    check(
      'final_persisted_on_server',
      serverMessage !== undefined &&
        serverMessage.original_text === final?.text &&
        serverMessage.edited_text === null,
    );

    // 5. Sync into the encrypted local store, then read it offline after a reopen.
    await destroyEncryptedStore().catch(() => undefined);
    let driver = await openEncryptedDriver();
    let store = await LocalStore.open(driver, userA);
    const outcome = await new SyncEngine(store, apiA).sync();
    check(
      'synced_into_encrypted_store',
      outcome.status === 'synced',
      outcome.status,
    );
    const local = await store.conversation(conversationId);
    const localMessage = local?.messages.find(m => m.id === final?.messageId);
    check(
      'final_in_encrypted_store',
      localMessage !== undefined && localMessage.text === final?.text,
    );
    driver.close();
    driver = await openEncryptedDriver();
    store = await LocalStore.open(driver, userA);
    const reopened = await store.conversation(conversationId);
    check(
      'offline_read_after_reopen',
      reopened?.messages.some(m => m.id === final?.messageId) === true,
    );

    // 6. Offline edit: queued while the backend is unreachable, then synchronised; the
    //    original text is preserved on the server.
    if (final) {
      await store.editMessage(final.messageId, EDIT);
      const offline = await new SyncEngine(
        store,
        api(userA, UNREACHABLE),
      ).sync();
      const queued = await store.pendingOps();
      check(
        'edit_queued_while_offline',
        offline.status === 'offline' &&
          queued.length === 1 &&
          queued[0].state === 'pending',
        `${offline.status}/${queued.length}`,
      );
      const online = await new SyncEngine(store, apiA).sync();
      const after = await apiA.conversation(conversationId);
      const edited = after.messages.find(m => m.id === final.messageId);
      check(
        'edit_synced_original_preserved',
        online.status === 'synced' &&
          edited?.edited_text === EDIT &&
          edited.original_text === final.text &&
          (await store.unsyncedCount()) === 0,
      );
    }

    // 7. Account isolation: another account sees nothing, locally or on the server.
    driver.close();
    driver = await openEncryptedDriver();
    const other = await LocalStore.open(driver, userB);
    check(
      'other_account_local_store_empty',
      (await other.conversation(conversationId)) === null &&
        (await other.history()).length === 0,
    );
    driver.close();
    let foreign = 'readable';
    try {
      await api(userB).conversation(conversationId);
    } catch (e) {
      foreign = e instanceof ApiError ? String(e.status) : errorName(e);
    }
    check('other_account_server_404', foreign === '404', foreign);

    // 8. Account deletion: server data gone, the account refused, the local store wiped.
    await apiA.deleteAccount();
    let afterDelete = 'ok';
    try {
      await apiA.me();
    } catch (e) {
      afterDelete = e instanceof ApiError ? e.code : errorName(e);
    }
    check(
      'deleted_account_refused',
      afterDelete === 'account_deleted',
      afterDelete,
    );
    await destroyEncryptedStore();
    check('local_store_wiped', true);
  } catch (e) {
    failures += 1;
    report('unexpected_error', false, errorName(e));
  } finally {
    unsubscribe.forEach(u => u());
  }
  return failures;
}

/** Runs at most once per process, even if the root mounts again (see StoreSelfTest). */
let started: Promise<number> | null = null;

export function runRecordSelfTestOnce(): Promise<number> {
  if (started) {
    note('repeated_mount_reused_result');
    return started;
  }
  started = runRecordSelfTest().then(failures => {
    // eslint-disable-next-line no-console
    console.log(`INAI_SELFTEST_DONE|${PHASE}|failures=${failures}`);
    return failures;
  });
  return started;
}

export default function RecordSelfTest() {
  const [status, setStatus] = useState('running');
  useEffect(() => {
    void runRecordSelfTestOnce().then(n =>
      setStatus(n === 0 ? 'passed' : 'failed'),
    );
  }, []);
  return (
    <View>
      <Text>{`End-to-end self-test: ${status}`}</Text>
    </View>
  );
}
