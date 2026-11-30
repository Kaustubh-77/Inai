/**
 * Minimal SQL driver seam for the local store. Production uses op-sqlite with SQLCipher
 * (`openEncryptedDriver`); tests use an in-memory SQLite (sql.js) with the same SQL.
 */

export type SqlValue = string | number | null;
export type Row = Record<string, SqlValue>;

export interface SqlExecutor {
  query<T extends Row = Row>(sql: string, params?: SqlValue[]): Promise<T[]>;
  run(sql: string, params?: SqlValue[]): Promise<void>;
}

export interface SqlDriver extends SqlExecutor {
  /** All statements commit together or not at all. */
  transaction(fn: (tx: SqlExecutor) => Promise<void>): Promise<void>;
  close(): void;
  /** Closes and deletes the database file. */
  destroy(): Promise<void>;
}

/** The encrypted store cannot be used. The app never falls back to an unencrypted database. */
export class LocalStoreUnavailableError extends Error {
  constructor(readonly reason: LocalStoreFailure) {
    super(reason);
    this.name = 'LocalStoreUnavailableError';
  }
}

export type LocalStoreFailure =
  | 'key_store_missing'
  | 'key_unavailable'
  | 'sqlcipher_missing'
  | 'not_encrypted'
  | 'unreadable'
  | 'open_failed';
