/**
 * Local store schema (T3.4). Versioned, forward-only migrations tracked by `PRAGMA user_version`.
 *
 * The device is a cache of server state plus queued edits (design.md sections 6-7):
 * - server tables hold the last synchronised server values only;
 * - `pending_ops` holds the user's queued edits; displayed values overlay them on the server
 *   values, so a pull never overwrites an unsynchronised edit.
 * No audio, no tokens and no keys are ever stored here. `original_text` cannot change locally.
 */

import type { SqlDriver } from './driver';

export const MIGRATIONS: ReadonlyArray<ReadonlyArray<string>> = [
  // 1: initial schema
  [
    `CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)`,
    `CREATE TABLE day_sessions (
      id TEXT PRIMARY KEY,
      local_date TEXT NOT NULL,
      timezone TEXT NOT NULL,
      status TEXT NOT NULL,
      started_at TEXT,
      ended_at TEXT,
      sync_rev INTEGER NOT NULL
    )`,
    `CREATE TABLE conversations (
      id TEXT PRIMARY KEY,
      day_session_id TEXT,
      local_date TEXT NOT NULL,
      timezone TEXT NOT NULL,
      title TEXT,
      source TEXT NOT NULL,
      status TEXT NOT NULL,
      language TEXT,
      started_at TEXT,
      ended_at TEXT,
      sync_rev INTEGER NOT NULL
    )`,
    `CREATE INDEX conversations_by_date ON conversations (local_date, started_at)`,
    `CREATE TABLE messages (
      id TEXT PRIMARY KEY,
      conversation_id TEXT NOT NULL,
      stream_id TEXT,
      original_text TEXT NOT NULL,
      edited_text TEXT,
      edited_at TEXT,
      language TEXT,
      started_at TEXT,
      ended_at TEXT,
      timestamp_source TEXT NOT NULL,
      sync_rev INTEGER NOT NULL,
      search_text TEXT NOT NULL,
      search_norm_version INTEGER NOT NULL
    )`,
    `CREATE INDEX messages_by_conversation ON messages (conversation_id, started_at)`,
    `CREATE TRIGGER messages_original_immutable
      BEFORE UPDATE OF original_text ON messages
      WHEN NEW.original_text IS NOT OLD.original_text
      BEGIN SELECT RAISE(ABORT, 'original_text is immutable'); END`,
    `CREATE TABLE bookmarks (
      id TEXT PRIMARY KEY,
      message_id TEXT NOT NULL UNIQUE,
      note TEXT,
      sync_rev INTEGER NOT NULL
    )`,
    `CREATE TABLE capture_gaps (
      id TEXT PRIMARY KEY,
      conversation_id TEXT,
      day_session_id TEXT,
      stream_id TEXT,
      reason TEXT NOT NULL,
      started_at TEXT NOT NULL,
      start_estimated INTEGER NOT NULL,
      ended_at TEXT,
      end_estimated INTEGER NOT NULL,
      sync_rev INTEGER NOT NULL
    )`,
    `CREATE INDEX gaps_by_conversation ON capture_gaps (conversation_id, started_at)`,
    `CREATE TABLE pending_ops (
      seq INTEGER PRIMARY KEY AUTOINCREMENT,
      id TEXT NOT NULL UNIQUE,
      kind TEXT NOT NULL CHECK (kind IN
        ('edit_message', 'rename_conversation', 'bookmark_add', 'bookmark_remove')),
      entity_id TEXT NOT NULL,
      payload TEXT NOT NULL,
      state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'conflict', 'rejected')),
      conflict TEXT,
      attempts INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL
    )`,
    `CREATE INDEX pending_by_entity ON pending_ops (entity_id, kind)`,
  ],
];

export const SCHEMA_VERSION = MIGRATIONS.length;

/** Applies missing migrations in order, each in its own transaction. Never goes backwards. */
export async function migrate(db: SqlDriver): Promise<number> {
  const [row] = await db.query<{ user_version: number }>('PRAGMA user_version');
  const current = Number(row?.user_version ?? 0);
  if (current > SCHEMA_VERSION) {
    // Written by a newer app version: refuse rather than corrupt it.
    throw new Error('local_store_newer_than_app');
  }
  for (let version = current; version < SCHEMA_VERSION; version++) {
    await db.transaction(async tx => {
      for (const statement of MIGRATIONS[version]) {
        await tx.run(statement);
      }
      await tx.run(`PRAGMA user_version = ${version + 1}`);
    });
  }
  return SCHEMA_VERSION;
}
