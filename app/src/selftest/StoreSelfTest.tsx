/**
 * Runtime self-test of the encrypted local store, run by the CI emulator job (debuggable builds
 * only; see index.js and MainActivity). It exercises the real op-sqlite/SQLCipher build and the
 * real Android Keystore, and reports through logcat lines that the CI script reads:
 *
 *   INAI_SELFTEST|<phase>|<check>|PASS|FAIL|<detail>
 *   INAI_SELFTEST_DONE|<phase>|failures=<n>
 *
 * Only synthetic data is used. Keys are never printed. Phases (the CI script restarts the app
 * between them, so persistence is checked across process death):
 *   store-write   create the store, write a marker, reopen, plus a plaintext control database.
 *   store-verify  reopen in a new process, wrong-key and no-key rejection, key loss, wipe.
 *   store-corrupt the wrapped key file was damaged by the CI script: the store must fail closed.
 */

import React, { useEffect, useState } from 'react';
import { Text, View } from 'react-native';
import NativeKeyStore from '../native/specs/NativeInaiKeyStore';
import {
  DATABASE_NAME,
  destroyEncryptedStore,
  openEncryptedDriver,
} from '../store/encryptedDriver';
import { LocalStoreUnavailableError, type SqlDriver } from '../store/driver';

export const SELFTEST_MARKER = 'INAI_SELFTEST_MARKER_7f3a9c51';
export const PLAIN_CONTROL_DB = 'inai-selftest-plain-control.db';

type Phase = 'store-write' | 'store-verify' | 'store-corrupt';

interface OpResult {
  rows: Array<Record<string, unknown>>;
}
interface OpDb {
  execute(
    sql: string,
    params?: Array<string | number | null>,
  ): Promise<OpResult>;
  close(): void;
}
type OpOpen = (options: { name: string; encryptionKey?: string }) => OpDb;

const WRONG_KEY = `x'${'00'.repeat(32)}'`;

function report(
  phase: string,
  check: string,
  ok: boolean,
  detail = '',
): boolean {
  // eslint-disable-next-line no-console
  console.log(
    `INAI_SELFTEST|${phase}|${check}|${ok ? 'PASS' : 'FAIL'}|${detail}`,
  );
  return ok;
}

function errorName(error: unknown): string {
  if (error instanceof LocalStoreUnavailableError) {
    return `LocalStoreUnavailableError:${error.reason}`;
  }
  return error instanceof Error ? error.constructor.name : 'unknown';
}

function opOpen(): OpOpen {
  return require('@op-engineering/op-sqlite').open as OpOpen;
}

async function readMarker(db: SqlDriver): Promise<string | null> {
  const rows = await db.query<{ v: string }>('SELECT v FROM selftest');
  return rows[0]?.v ?? null;
}

/** Opens the file with the given key (or none) and reports whether any data could be read. */
async function tryRead(
  key: string | undefined,
): Promise<'rejected' | 'readable'> {
  let db: OpDb | null = null;
  try {
    db = opOpen()({ name: DATABASE_NAME, encryptionKey: key });
    const rows = (await db.execute('SELECT v FROM selftest')).rows;
    return rows.length > 0 ? 'readable' : 'rejected';
  } catch {
    return 'rejected';
  } finally {
    try {
      db?.close();
    } catch {
      // Closing a database that never opened is not a test result.
    }
  }
}

async function writeMarker(db: SqlDriver): Promise<void> {
  await db.run('CREATE TABLE IF NOT EXISTS selftest (v TEXT NOT NULL)');
  await db.run('DELETE FROM selftest');
  await db.run('INSERT INTO selftest (v) VALUES (?)', [SELFTEST_MARKER]);
}

async function phaseWrite(): Promise<number> {
  const p = 'store-write';
  let failures = 0;
  const check = (name: string, ok: boolean, detail?: string) => {
    if (!report(p, name, ok, detail)) {
      failures += 1;
    }
  };
  await destroyEncryptedStore();
  const db = await openEncryptedDriver();
  const version = await db.query<{ cipher_version: string }>(
    'PRAGMA cipher_version',
  );
  check(
    'sqlcipher_linked',
    (version[0]?.cipher_version ?? '').length > 0,
    version[0]?.cipher_version,
  );
  await writeMarker(db);
  db.close();
  const reopened = await openEncryptedDriver();
  check(
    'reopen_reads_marker',
    (await readMarker(reopened)) === SELFTEST_MARKER,
  );
  reopened.close();
  // Control: the same marker in a database opened without a key IS plaintext on disk. The CI
  // script greps both files; finding the marker here proves the grep can detect plaintext.
  const control = opOpen()({ name: PLAIN_CONTROL_DB });
  await control.execute(
    'CREATE TABLE IF NOT EXISTS selftest (v TEXT NOT NULL)',
  );
  await control.execute('DELETE FROM selftest');
  await control.execute('INSERT INTO selftest (v) VALUES (?)', [
    SELFTEST_MARKER,
  ]);
  control.close();
  check('plaintext_control_written', true);
  return failures;
}

async function phaseVerify(): Promise<number> {
  const p = 'store-verify';
  let failures = 0;
  const check = (name: string, ok: boolean, detail?: string) => {
    if (!report(p, name, ok, detail)) {
      failures += 1;
    }
  };
  // 1. New process: the Keystore-wrapped key still unwraps and the data persisted.
  const db = await openEncryptedDriver();
  check('persists_across_restart', (await readMarker(db)) === SELFTEST_MARKER);
  db.close();
  // 2. Wrong key and no key must not read anything.
  check('wrong_key_rejected', (await tryRead(WRONG_KEY)) === 'rejected');
  check('no_key_rejected', (await tryRead(undefined)) === 'rejected');
  // 3. Key loss: delete the key, a new key is created, and the old file must be refused
  //    (fail closed), never opened as a fresh or plaintext database.
  await NativeKeyStore?.deleteDatabaseKey();
  let lossResult = 'opened';
  try {
    const d = await openEncryptedDriver();
    d.close();
  } catch (e) {
    lossResult = errorName(e);
  }
  check(
    'key_loss_fails_closed',
    lossResult === 'LocalStoreUnavailableError:unreadable',
    lossResult,
  );
  // 4. Recovery: wipe (file and key), then a fresh empty store works.
  await destroyEncryptedStore();
  const fresh = await openEncryptedDriver();
  let leftover = 'empty';
  try {
    leftover =
      (await readMarker(fresh)) === SELFTEST_MARKER ? 'old data' : 'empty';
  } catch {
    leftover = 'empty'; // the table does not exist in a fresh store
  }
  check('wipe_then_fresh_store_empty', leftover === 'empty', leftover);
  fresh.close();
  return failures;
}

async function phaseCorrupt(): Promise<number> {
  const p = 'store-corrupt';
  let failures = 0;
  const check = (name: string, ok: boolean, detail?: string) => {
    if (!report(p, name, ok, detail)) {
      failures += 1;
    }
  };
  // The wrapped key file was damaged: AES-GCM authentication must fail and the store must not
  // open at all.
  let result = 'opened';
  try {
    const d = await openEncryptedDriver();
    d.close();
  } catch (e) {
    result = errorName(e);
  }
  check(
    'corrupt_key_fails_closed',
    result === 'LocalStoreUnavailableError:key_unavailable',
    result,
  );
  // Recovery path used by the app: wipe, then start fresh.
  await destroyEncryptedStore();
  const fresh = await openEncryptedDriver();
  fresh.close();
  check('recovers_after_wipe', true);
  return failures;
}

export async function runStoreSelfTest(phase: Phase): Promise<number> {
  let failures = 0;
  try {
    failures =
      phase === 'store-write'
        ? await phaseWrite()
        : phase === 'store-verify'
        ? await phaseVerify()
        : await phaseCorrupt();
  } catch (e) {
    failures += 1;
    report(phase, 'unexpected_error', false, errorName(e));
  }
  // eslint-disable-next-line no-console
  console.log(`INAI_SELFTEST_DONE|${phase}|failures=${failures}`);
  return failures;
}

/**
 * The root component can mount more than once in one process (for example when the activity is
 * recreated on a freshly booted emulator). Two concurrent runs of a phase would interfere: the
 * second run's destroyEncryptedStore() deletes the key while the first is opening the store.
 * Each phase therefore runs at most once per process; a repeated mount reuses the first result.
 */
const startedPhases = new Map<Phase, Promise<number>>();

export function runStoreSelfTestOnce(phase: Phase): Promise<number> {
  const existing = startedPhases.get(phase);
  if (existing) {
    // eslint-disable-next-line no-console
    console.log(`INAI_SELFTEST_NOTE|${phase}|repeated_mount_reused_result`);
    return existing;
  }
  const run = runStoreSelfTest(phase);
  startedPhases.set(phase, run);
  return run;
}

export default function StoreSelfTest({ phase }: { phase: Phase }) {
  const [status, setStatus] = useState('running');
  useEffect(() => {
    void runStoreSelfTestOnce(phase).then(n =>
      setStatus(n === 0 ? 'passed' : 'failed'),
    );
  }, [phase]);
  return (
    <View>
      <Text>{`Store self-test ${phase}: ${status}`}</Text>
    </View>
  );
}
