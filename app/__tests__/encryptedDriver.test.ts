import { LocalStoreUnavailableError } from '../src/store/driver';
import {
  DATABASE_NAME,
  destroyEncryptedStore,
  openEncryptedDriver,
} from '../src/store/encryptedDriver';
import type { Spec } from '../src/native/specs/NativeInaiKeyStore';

const KEY = `x'${'AB'.repeat(32)}'`;

function keyStore(over: Partial<Spec> = {}): Spec & { calls: string[] } {
  const calls: string[] = [];
  return {
    calls,
    getDatabaseKey: async () => {
      calls.push('getDatabaseKey');
      return KEY;
    },
    hasDatabaseKey: async () => true,
    deleteDatabaseKey: async () => {
      calls.push('deleteDatabaseKey');
    },
    isPlaintextDatabase: async () => false,
    deleteDatabaseFile: async (name: string) => {
      calls.push(`deleteDatabaseFile:${name}`);
    },
    ...over,
  } as Spec & { calls: string[] };
}

function fakeOpen(cipherVersion: string | null, readFails = false) {
  const state = {
    opened: [] as Array<{ name: string; encryptionKey: string }>,
    closed: false,
  };
  const open = () => (options: { name: string; encryptionKey: string }) => {
    state.opened.push(options);
    return {
      execute: async (sql: string) => {
        if (sql === 'PRAGMA cipher_version') {
          return {
            rows: cipherVersion ? [{ cipher_version: cipherVersion }] : [],
          };
        }
        if (readFails && sql.includes('sqlite_master')) {
          throw new Error('file is not a database');
        }
        return { rows: [] };
      },
      transaction: async () => undefined,
      close: () => {
        state.closed = true;
      },
      delete: () => undefined,
    };
  };
  return { open, state };
}

async function failure(promise: Promise<unknown>): Promise<string> {
  try {
    await promise;
  } catch (e) {
    expect(e).toBeInstanceOf(LocalStoreUnavailableError);
    return (e as LocalStoreUnavailableError).reason;
  }
  throw new Error('expected a failure');
}

describe('encrypted local store driver (fails closed)', () => {
  it('opens with the platform key and verifies SQLCipher', async () => {
    const { open, state } = fakeOpen('4.19.0 community');
    const driver = await openEncryptedDriver(keyStore(), open);
    expect(state.opened).toEqual([{ name: DATABASE_NAME, encryptionKey: KEY }]);
    expect(state.closed).toBe(false);
    driver.close();
  });

  it('refuses without a native key store', async () => {
    const { open, state } = fakeOpen('4.19.0');
    expect(await failure(openEncryptedDriver(null, open))).toBe(
      'key_store_missing',
    );
    expect(state.opened).toEqual([]);
  });

  it('refuses when the key cannot be read', async () => {
    const { open, state } = fakeOpen('4.19.0');
    const keys = keyStore({
      getDatabaseKey: async () => {
        throw new Error('key_unavailable');
      },
    });
    expect(await failure(openEncryptedDriver(keys, open))).toBe(
      'key_unavailable',
    );
    expect(state.opened).toEqual([]);
  });

  it('refuses a build without SQLCipher and closes the database', async () => {
    const { open, state } = fakeOpen(null);
    expect(await failure(openEncryptedDriver(keyStore(), open))).toBe(
      'sqlcipher_missing',
    );
    expect(state.closed).toBe(true);
  });

  it('refuses a file with a plaintext header', async () => {
    const { open, state } = fakeOpen('4.19.0');
    const keys = keyStore({ isPlaintextDatabase: async () => true });
    expect(await failure(openEncryptedDriver(keys, open))).toBe(
      'not_encrypted',
    );
    expect(state.closed).toBe(true);
  });

  it('reports an unreadable store (wrong key) instead of opening it', async () => {
    const { open, state } = fakeOpen('4.19.0', true);
    expect(await failure(openEncryptedDriver(keyStore(), open))).toBe(
      'unreadable',
    );
    expect(state.closed).toBe(true);
  });

  it('destroy deletes the key first (crypto-erase), then the file natively', async () => {
    const keys = keyStore();
    await destroyEncryptedStore(keys);
    expect(keys.calls).toEqual([
      'deleteDatabaseKey',
      `deleteDatabaseFile:${DATABASE_NAME}`,
    ]);
  });

  it('destroy still deletes the file when deleting the key fails, and reports it', async () => {
    const keys = keyStore({
      deleteDatabaseKey: async () => {
        keys.calls.push('deleteDatabaseKey:failed');
        throw new Error('keystore_error');
      },
    });
    await expect(destroyEncryptedStore(keys)).rejects.toThrow('keystore_error');
    expect(keys.calls).toEqual([
      'deleteDatabaseKey:failed',
      `deleteDatabaseFile:${DATABASE_NAME}`,
    ]);
  });
});
