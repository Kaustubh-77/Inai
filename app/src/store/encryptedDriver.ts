/**
 * Opens the local store with op-sqlite built against SQLCipher (A2). Fails closed: if the key
 * store, SQLCipher or the key is not available, or the file turns out not to be encrypted, it
 * throws `LocalStoreUnavailableError` and never opens a plaintext database.
 *
 * The key comes from the platform key store (Android Keystore-wrapped / iOS Keychain). It is
 * held in a local variable only for the `open` call and is never stored or logged.
 */

import NativeKeyStore, {
  type Spec as KeyStoreSpec,
} from '../native/specs/NativeInaiKeyStore';
import {
  LocalStoreUnavailableError,
  type Row,
  type SqlDriver,
  type SqlExecutor,
  type SqlValue,
} from './driver';

export const DATABASE_NAME = 'inai-local-store.db';

interface OpQueryResult {
  rows: Array<Record<string, unknown>>;
}
interface OpTx {
  execute(sql: string, params?: SqlValue[]): Promise<OpQueryResult>;
}
interface OpDb extends OpTx {
  transaction(fn: (tx: OpTx) => Promise<void>): Promise<void>;
  close(): void;
  delete(): void;
}
type OpOpen = (options: { name: string; encryptionKey: string }) => OpDb;

function executor(target: OpTx): SqlExecutor {
  return {
    async query<T extends Row = Row>(sql: string, params: SqlValue[] = []) {
      const result = await target.execute(sql, params);
      return result.rows as T[];
    },
    async run(sql: string, params: SqlValue[] = []) {
      await target.execute(sql, params);
    },
  };
}

function wrap(db: OpDb, keys: KeyStoreSpec): SqlDriver {
  return {
    ...executor(db),
    transaction: fn => db.transaction(tx => fn(executor(tx))),
    close: () => db.close(),
    // Wipe: the file and its key both go, so nothing of the old store can be recovered.
    destroy: async () => {
      db.close();
      await destroyEncryptedStore(keys);
    },
  };
}

function loadOpen(): OpOpen {
  // Loaded lazily: the JSI module exists only in a native build.
  return require('@op-engineering/op-sqlite').open as OpOpen;
}

async function ensureEncrypted(
  db: OpDb,
  keys: KeyStoreSpec,
): Promise<LocalStoreUnavailableError | null> {
  const version = await db.execute('PRAGMA cipher_version');
  const value = version.rows[0]?.cipher_version;
  if (typeof value !== 'string' || value.length === 0) {
    return new LocalStoreUnavailableError('sqlcipher_missing');
  }
  try {
    // With a wrong key SQLCipher fails on the first read.
    await db.execute('SELECT count(*) AS n FROM sqlite_master');
  } catch {
    return new LocalStoreUnavailableError('unreadable');
  }
  // Force a write so the file exists, then check it has no plaintext SQLite header.
  await db.execute(
    'CREATE TABLE IF NOT EXISTS store_probe (id INTEGER PRIMARY KEY)',
  );
  if (await keys.isPlaintextDatabase(DATABASE_NAME)) {
    return new LocalStoreUnavailableError('not_encrypted');
  }
  return null;
}

export async function openEncryptedDriver(
  keys: KeyStoreSpec | null | undefined = NativeKeyStore,
  open: () => OpOpen = loadOpen,
): Promise<SqlDriver> {
  if (!keys) {
    throw new LocalStoreUnavailableError('key_store_missing');
  }
  let encryptionKey: string;
  try {
    encryptionKey = await keys.getDatabaseKey();
  } catch {
    throw new LocalStoreUnavailableError('key_unavailable');
  }
  let db: OpDb;
  try {
    db = open()({ name: DATABASE_NAME, encryptionKey });
  } catch {
    throw new LocalStoreUnavailableError('open_failed');
  } finally {
    encryptionKey = '';
  }
  let problem: LocalStoreUnavailableError | null;
  try {
    problem = await ensureEncrypted(db, keys);
  } catch {
    problem = new LocalStoreUnavailableError('open_failed');
  }
  if (problem) {
    db.close();
    throw problem;
  }
  return wrap(db, keys);
}

/**
 * Deletes the database key and file (sign-out, account deletion, or an unreadable store).
 * The key goes first: once it is gone the file cannot be decrypted, so the data is erased even
 * if deleting the file then fails. The file is deleted natively without opening it, so a
 * database that cannot be decrypted is discarded and never opened without encryption. Both
 * deletions are always attempted; the first failure is reported.
 */
export async function destroyEncryptedStore(
  keys: KeyStoreSpec | null | undefined = NativeKeyStore,
): Promise<void> {
  if (!keys) {
    throw new LocalStoreUnavailableError('key_store_missing');
  }
  let failure: unknown = null;
  try {
    await keys.deleteDatabaseKey();
  } catch (e) {
    failure = e;
  }
  try {
    await keys.deleteDatabaseFile(DATABASE_NAME);
  } catch (e) {
    failure = failure ?? e;
  }
  if (failure !== null) {
    throw failure;
  }
}
