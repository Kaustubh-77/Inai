/**
 * Test-only SQL driver: in-memory SQLite compiled to WebAssembly (sql.js). It runs the same SQL
 * and migrations as the device store, without encryption (tests never touch real data).
 */

import initSqlJs, { type Database } from 'sql.js';

import type {
  Row,
  SqlDriver,
  SqlExecutor,
  SqlValue,
} from '../src/store/driver';

function executor(db: Database): SqlExecutor {
  return {
    async query<T extends Row = Row>(sql: string, params: SqlValue[] = []) {
      const statement = db.prepare(sql);
      try {
        statement.bind(params);
        const rows: T[] = [];
        while (statement.step()) {
          rows.push(statement.getAsObject() as T);
        }
        return rows;
      } finally {
        statement.free();
      }
    },
    async run(sql: string, params: SqlValue[] = []) {
      db.run(sql, params);
    },
  };
}

export async function openTestDriver(): Promise<
  SqlDriver & { destroyed: boolean; raw: Database }
> {
  const SQL = await initSqlJs();
  const db = new SQL.Database();
  const base = executor(db);
  let chain: Promise<void> = Promise.resolve();
  const driver = {
    ...base,
    raw: db,
    destroyed: false,
    async transaction(fn: (tx: SqlExecutor) => Promise<void>) {
      // Serialise transactions, as op-sqlite does.
      const next = chain.then(async () => {
        db.run('BEGIN');
        try {
          await fn(base);
          db.run('COMMIT');
        } catch (e) {
          db.run('ROLLBACK');
          throw e;
        }
      });
      chain = next.catch(() => undefined);
      return next;
    },
    close: () => db.close(),
    async destroy() {
      driver.destroyed = true;
      db.close();
    },
  };
  return driver;
}
