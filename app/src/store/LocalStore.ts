/**
 * Encrypted local store repository (T3.4, T3.5). Offline reading, search and editing of
 * previously synchronised transcripts, with a queue of pending operations (A3).
 *
 * Displayed values = server values overlaid with the user's pending operations. A pull only
 * writes server values, so it can never overwrite an unsynchronised edit; conflicts are kept
 * for the user to resolve (A4). `original_text` is immutable (trigger-enforced).
 */

import type {
  SyncBookmark,
  SyncConversation,
  SyncMessage,
  SyncPage,
} from '../api/client';
import { newId } from '../api/client';
import {
  normalizeSearchText,
  SEARCH_NORM_VERSION,
} from '../domain/normalization';
import type {
  CaptureGap,
  ConversationStatus,
  ConversationSummary,
  DayGroup,
  GapReason,
  TimestampSource,
} from '../domain/types';
import type { SqlDriver, SqlExecutor, SqlValue } from './driver';
import { migrate } from './schema';

export type PendingKind =
  | 'edit_message'
  | 'rename_conversation'
  | 'bookmark_add'
  | 'bookmark_remove';

export interface PendingOp {
  seq: number;
  id: string;
  kind: PendingKind;
  entityId: string;
  /** New value (edited text or title; null = revert / clear). */
  value: string | null;
  /** Server value this edit was based on (compare-and-set). */
  expected: string | null;
  state: 'pending' | 'conflict' | 'rejected';
  /** Server's current value when the edit conflicted. */
  conflict: ConflictInfo | null;
  attempts: number;
}

export interface ConflictInfo {
  /** The value currently on the server (edited text or title). */
  serverValue: string | null;
  originalText?: string;
  code: string;
}

export interface LocalMessage {
  id: string;
  conversationId: string;
  originalText: string;
  /** Server-confirmed correction. */
  serverEditedText: string | null;
  /** What the user sees: pending edit if any, else the server correction, else the original. */
  text: string;
  edited: boolean;
  startedAt: string | null;
  endedAt: string | null;
  timestampSource: TimestampSource;
  bookmarked: boolean;
  /** A queued edit or bookmark change not yet confirmed by the server. */
  pending: boolean;
  conflict: PendingOp | null;
}

export interface LocalGap extends CaptureGap {
  conversation_id: string | null;
}

export interface LocalConversation {
  summary: ConversationSummary;
  /** Title as shown: pending rename if any. */
  title: string | null;
  titlePending: boolean;
  titleConflict: PendingOp | null;
  messages: LocalMessage[];
  gaps: LocalGap[];
}

export interface SearchHit {
  messageId: string;
  conversationId: string;
  text: string;
  startedAt: string | null;
  localDate: string;
  timezone: string;
  title: string | null;
}

const META_CURSOR = 'sync_cursor';
const META_OWNER = 'owner_uid';

function str(value: SqlValue | undefined): string | null {
  return value === null || value === undefined ? null : String(value);
}

function rowToOp(row: Record<string, SqlValue>): PendingOp {
  const payload = JSON.parse(String(row.payload)) as {
    value: string | null;
    expected: string | null;
  };
  return {
    seq: Number(row.seq),
    id: String(row.id),
    kind: String(row.kind) as PendingKind,
    entityId: String(row.entity_id),
    value: payload.value,
    expected: payload.expected,
    state: String(row.state) as PendingOp['state'],
    conflict: row.conflict
      ? (JSON.parse(String(row.conflict)) as ConflictInfo)
      : null,
    attempts: Number(row.attempts),
  };
}

export class LocalStore {
  /** Operations currently being sent; a new edit never coalesces into one of these. */
  private readonly inFlight = new Set<string>();

  private constructor(private readonly db: SqlDriver) {}

  beginOp(id: string): void {
    this.inFlight.add(id);
  }

  endOp(id: string): void {
    this.inFlight.delete(id);
  }

  /** Runs migrations. A store written for another account is wiped first (A12). */
  static async open(db: SqlDriver, ownerUid: string): Promise<LocalStore> {
    await migrate(db);
    const store = new LocalStore(db);
    const owner = await store.meta(META_OWNER);
    if (owner !== null && owner !== ownerUid) {
      await store.clearAll(db);
    }
    await store.setMeta(db, META_OWNER, ownerUid);
    return store;
  }

  close(): void {
    this.db.close();
  }

  /** Sign-out and account deletion: delete the database file and its key. */
  async wipe(): Promise<void> {
    await this.db.destroy();
  }

  // --- meta ------------------------------------------------------------------------------

  private async meta(key: string): Promise<string | null> {
    const [row] = await this.db.query<{ value: string }>(
      'SELECT value FROM meta WHERE key = ?',
      [key],
    );
    return row ? String(row.value) : null;
  }

  private async setMeta(tx: SqlExecutor, key: string, value: string) {
    await tx.run(
      'INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value',
      [key, value],
    );
  }

  async cursor(): Promise<number> {
    return Number((await this.meta(META_CURSOR)) ?? 0);
  }

  private async clearAll(tx: SqlExecutor) {
    for (const table of [
      'day_sessions',
      'conversations',
      'messages',
      'bookmarks',
      'capture_gaps',
      'pending_ops',
      'meta',
    ]) {
      await tx.run(`DELETE FROM ${table}`);
    }
  }

  // --- applying server changes ------------------------------------------------------------

  /**
   * Applies one sync page and its cursor atomically. With `replaceAll` (full resync after
   * `cursor_expired`), the cached server rows are dropped in the same transaction, so the
   * offline cache is never left empty if the download fails part-way. Queued edits are kept.
   */
  async applyPage(
    page: SyncPage,
    options: { replaceAll?: boolean } = {},
  ): Promise<void> {
    await this.db.transaction(async tx => {
      if (options.replaceAll) {
        await this.clearServerRows(tx);
      }
      for (const d of page.day_sessions) {
        await tx.run(
          `INSERT INTO day_sessions (id, local_date, timezone, status, started_at, ended_at, sync_rev)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT (id) DO UPDATE SET local_date = excluded.local_date,
             timezone = excluded.timezone, status = excluded.status,
             started_at = excluded.started_at, ended_at = excluded.ended_at,
             sync_rev = excluded.sync_rev`,
          [
            d.id,
            d.local_date,
            d.timezone,
            d.status,
            d.started_at,
            d.ended_at,
            d.sync_rev,
          ],
        );
      }
      for (const c of page.conversations) {
        await this.upsertConversation(tx, c);
      }
      for (const m of page.messages) {
        await this.upsertMessage(tx, m);
      }
      for (const b of page.bookmarks) {
        await this.upsertBookmark(tx, b);
      }
      for (const g of page.capture_gaps) {
        await tx.run(
          `INSERT INTO capture_gaps (id, conversation_id, day_session_id, stream_id, reason,
             started_at, start_estimated, ended_at, end_estimated, sync_rev)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT (id) DO UPDATE SET conversation_id = excluded.conversation_id,
             day_session_id = excluded.day_session_id, reason = excluded.reason,
             started_at = excluded.started_at, start_estimated = excluded.start_estimated,
             ended_at = excluded.ended_at, end_estimated = excluded.end_estimated,
             sync_rev = excluded.sync_rev`,
          [
            g.id,
            g.conversation_id,
            g.day_session_id,
            g.stream_id,
            g.reason,
            g.started_at,
            g.start_estimated ? 1 : 0,
            g.ended_at,
            g.end_estimated ? 1 : 0,
            g.sync_rev,
          ],
        );
      }
      for (const t of page.tombstones) {
        const table = TOMBSTONE_TABLES[t.entity_type];
        if (table) {
          // Content-free tombstones: only the id is known, and only the row is removed.
          await tx.run(`DELETE FROM ${table} WHERE id = ?`, [t.entity_id]);
        }
      }
      await this.setMeta(tx, META_CURSOR, String(page.next_cursor));
    });
  }

  /** The server's change history expired (410): drop cached server rows, keep queued edits. */
  async resetForFullResync(): Promise<void> {
    await this.db.transaction(async tx => {
      await this.clearServerRows(tx);
      await this.setMeta(tx, META_CURSOR, '0');
    });
  }

  private async clearServerRows(tx: SqlExecutor): Promise<void> {
    for (const table of [
      'day_sessions',
      'conversations',
      'messages',
      'bookmarks',
      'capture_gaps',
    ]) {
      await tx.run(`DELETE FROM ${table}`);
    }
  }

  async upsertConversation(tx: SqlExecutor, c: SyncConversation) {
    await tx.run(
      `INSERT INTO conversations (id, day_session_id, local_date, timezone, title, source, status,
         language, started_at, ended_at, sync_rev)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT (id) DO UPDATE SET day_session_id = excluded.day_session_id,
         local_date = excluded.local_date, timezone = excluded.timezone, title = excluded.title,
         source = excluded.source, status = excluded.status, language = excluded.language,
         started_at = excluded.started_at, ended_at = excluded.ended_at,
         sync_rev = excluded.sync_rev
       WHERE excluded.sync_rev >= conversations.sync_rev`,
      [
        c.id,
        c.day_session_id,
        c.local_date,
        c.timezone,
        c.title,
        c.source,
        c.status,
        c.language,
        c.started_at,
        c.ended_at,
        c.sync_rev,
      ],
    );
  }

  async upsertMessage(tx: SqlExecutor, m: SyncMessage) {
    const pending = await this.latestOp(tx, m.id, ['edit_message']);
    const displayed =
      pending?.state === 'pending' && pending.kind === 'edit_message'
        ? pending.value ?? m.original_text
        : m.edited_text ?? m.original_text;
    await tx.run(
      `INSERT INTO messages (id, conversation_id, stream_id, original_text, edited_text, edited_at,
         language, started_at, ended_at, timestamp_source, sync_rev, search_text, search_norm_version)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT (id) DO UPDATE SET conversation_id = excluded.conversation_id,
         edited_text = excluded.edited_text, edited_at = excluded.edited_at,
         language = excluded.language, started_at = excluded.started_at,
         ended_at = excluded.ended_at, timestamp_source = excluded.timestamp_source,
         sync_rev = excluded.sync_rev, search_text = excluded.search_text,
         search_norm_version = excluded.search_norm_version
       WHERE excluded.sync_rev >= messages.sync_rev`,
      [
        m.id,
        m.conversation_id,
        m.stream_id,
        m.original_text,
        m.edited_text,
        m.edited_at,
        m.language,
        m.started_at,
        m.ended_at,
        m.timestamp_source,
        m.sync_rev,
        normalizeSearchText(displayed),
        SEARCH_NORM_VERSION,
      ],
    );
  }

  async upsertBookmark(tx: SqlExecutor, b: SyncBookmark) {
    await tx.run('DELETE FROM bookmarks WHERE message_id = ? AND id <> ?', [
      b.message_id,
      b.id,
    ]);
    await tx.run(
      `INSERT INTO bookmarks (id, message_id, note, sync_rev) VALUES (?, ?, ?, ?)
       ON CONFLICT (id) DO UPDATE SET note = excluded.note, sync_rev = excluded.sync_rev`,
      [b.id, b.message_id, b.note, b.sync_rev],
    );
  }

  async removeBookmarkFor(tx: SqlExecutor, messageId: string) {
    await tx.run('DELETE FROM bookmarks WHERE message_id = ?', [messageId]);
  }

  // --- reading ----------------------------------------------------------------------------

  /** Day-wise history, newest day first. Standalone conversations appear under their date. */
  async history(): Promise<DayGroup[]> {
    const days = await this.db.query(
      'SELECT id, local_date, timezone, status, started_at, ended_at FROM day_sessions',
    );
    const conversations = await this.db.query(
      `SELECT c.*, (SELECT count(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
       FROM conversations c ORDER BY c.started_at`,
    );
    const titles = await this.pendingTitles();
    const groups = new Map<string, DayGroup>();
    const group = (date: string) => {
      let g = groups.get(date);
      if (!g) {
        g = { local_date: date, day_sessions: [], conversations: [] };
        groups.set(date, g);
      }
      return g;
    };
    const byDay = new Map<string, DayGroup['day_sessions'][number]>();
    for (const d of days) {
      const session = {
        id: String(d.id),
        timezone: String(d.timezone),
        status: String(d.status),
        started_at: str(d.started_at),
        ended_at: str(d.ended_at),
        conversations: [] as ConversationSummary[],
      };
      byDay.set(session.id, session);
      group(String(d.local_date)).day_sessions.push(session);
    }
    for (const c of conversations) {
      const summary = toSummary(c, titles);
      const day = summary.day_session_id
        ? byDay.get(summary.day_session_id)
        : undefined;
      if (day) {
        day.conversations.push(summary);
      } else {
        group(summary.local_date).conversations.push(summary);
      }
    }
    return [...groups.values()].sort((a, b) =>
      a.local_date < b.local_date ? 1 : a.local_date > b.local_date ? -1 : 0,
    );
  }

  async conversation(id: string): Promise<LocalConversation | null> {
    const [row] = await this.db.query(
      'SELECT * FROM conversations WHERE id = ?',
      [id],
    );
    if (!row) {
      return null;
    }
    const messageRows = await this.db.query(
      `SELECT m.*, EXISTS (SELECT 1 FROM bookmarks b WHERE b.message_id = m.id) AS bookmarked
       FROM messages m WHERE m.conversation_id = ? ORDER BY m.started_at, m.id`,
      [id],
    );
    const gapRows = await this.db.query(
      'SELECT * FROM capture_gaps WHERE conversation_id = ? ORDER BY started_at',
      [id],
    );
    const ops = await this.pendingOps();
    const latest = (entityId: string, kinds: PendingKind[]) => {
      let found: PendingOp | null = null;
      for (const op of ops) {
        if (op.entityId === entityId && kinds.includes(op.kind)) {
          found = op;
        }
      }
      return found;
    };
    const messages: LocalMessage[] = messageRows.map(m => {
      const messageId = String(m.id);
      const edit = latest(messageId, ['edit_message']);
      const mark = latest(messageId, ['bookmark_add', 'bookmark_remove']);
      const serverEdited = str(m.edited_text);
      const original = String(m.original_text);
      // A rejected or conflicting edit is not shown as the text; the server value is.
      const shownEdit =
        edit && edit.state === 'pending' ? edit.value : serverEdited;
      return {
        id: messageId,
        conversationId: id,
        originalText: original,
        serverEditedText: serverEdited,
        text: shownEdit ?? original,
        edited: shownEdit !== null,
        startedAt: str(m.started_at),
        endedAt: str(m.ended_at),
        timestampSource: String(m.timestamp_source) as TimestampSource,
        bookmarked:
          mark && mark.state === 'pending'
            ? mark.kind === 'bookmark_add'
            : Number(m.bookmarked) === 1,
        pending:
          (edit?.state === 'pending' || mark?.state === 'pending') === true,
        conflict: edit && edit.state !== 'pending' ? edit : null,
      };
    });
    const rename = latest(id, ['rename_conversation']);
    const summary = toSummary(row, new Map());
    return {
      summary,
      title:
        rename && rename.state === 'pending' ? rename.value : summary.title,
      titlePending: rename?.state === 'pending',
      titleConflict: rename && rename.state !== 'pending' ? rename : null,
      messages,
      gaps: gapRows.map(g => ({
        id: String(g.id),
        conversation_id: str(g.conversation_id),
        reason: String(g.reason) as GapReason,
        started_at: String(g.started_at),
        start_estimated: Number(g.start_estimated) === 1,
        ended_at: str(g.ended_at),
        end_estimated: Number(g.end_estimated) === 1,
        stream_id: String(g.stream_id ?? ''),
      })),
    };
  }

  /** Offline search over the normalised displayed text (same normalisation as the server). */
  async search(query: string, limit = 50): Promise<SearchHit[]> {
    const needle = normalizeSearchText(query);
    if (!needle) {
      return [];
    }
    const escaped = needle.replace(/[\\%_]/g, ch => `\\${ch}`);
    const rows = await this.db.query(
      `SELECT m.id, m.conversation_id, m.original_text, m.edited_text, m.started_at,
         c.local_date, c.timezone, c.title
       FROM messages m JOIN conversations c ON c.id = m.conversation_id
       WHERE m.search_text LIKE ? ESCAPE '\\'
       ORDER BY c.local_date DESC, m.started_at LIMIT ?`,
      [`%${escaped}%`, limit],
    );
    const ops = await this.pendingOps();
    return rows.map(r => {
      const pendingEdit = [...ops]
        .reverse()
        .find(
          op =>
            op.kind === 'edit_message' &&
            op.entityId === r.id &&
            op.state === 'pending',
        );
      const text = pendingEdit
        ? pendingEdit.value ?? String(r.original_text)
        : str(r.edited_text) ?? String(r.original_text);
      return {
        messageId: String(r.id),
        conversationId: String(r.conversation_id),
        text,
        startedAt: str(r.started_at),
        localDate: String(r.local_date),
        timezone: String(r.timezone),
        title: str(r.title),
      };
    });
  }

  // --- queued operations ------------------------------------------------------------------

  async pendingOps(): Promise<PendingOp[]> {
    const rows = await this.db.query('SELECT * FROM pending_ops ORDER BY seq');
    return rows.map(rowToOp);
  }

  /** The queued operation as stored now, or null if it was replaced or completed. */
  async pendingOp(id: string): Promise<PendingOp | null> {
    const [row] = await this.db.query(
      'SELECT * FROM pending_ops WHERE id = ?',
      [id],
    );
    return row ? rowToOp(row) : null;
  }

  /** Operations not yet confirmed by the server (sign-out warns about these). */
  async unsyncedCount(): Promise<number> {
    const [row] = await this.db.query<{ n: number }>(
      'SELECT count(*) AS n FROM pending_ops',
    );
    return Number(row?.n ?? 0);
  }

  private async latestOp(
    tx: SqlExecutor,
    entityId: string,
    kinds: PendingKind[],
  ): Promise<PendingOp | null> {
    const placeholders = kinds.map(() => '?').join(', ');
    const [row] = await tx.query(
      `SELECT * FROM pending_ops WHERE entity_id = ? AND kind IN (${placeholders})
       ORDER BY seq DESC LIMIT 1`,
      [entityId, ...kinds],
    );
    return row ? rowToOp(row) : null;
  }

  private async pendingTitles(): Promise<Map<string, string | null>> {
    const titles = new Map<string, string | null>();
    for (const op of await this.pendingOps()) {
      if (op.kind === 'rename_conversation' && op.state === 'pending') {
        titles.set(op.entityId, op.value);
      }
    }
    return titles;
  }

  private async refreshSearchText(tx: SqlExecutor, messageId: string) {
    const [m] = await tx.query(
      'SELECT original_text, edited_text FROM messages WHERE id = ?',
      [messageId],
    );
    if (!m) {
      return;
    }
    const pending = await this.latestOp(tx, messageId, ['edit_message']);
    const displayed =
      pending?.state === 'pending'
        ? pending.value ?? String(m.original_text)
        : str(m.edited_text) ?? String(m.original_text);
    await tx.run(
      'UPDATE messages SET search_text = ?, search_norm_version = ? WHERE id = ?',
      [normalizeSearchText(displayed), SEARCH_NORM_VERSION, messageId],
    );
  }

  /**
   * Queue a text correction (null reverts to the original). Coalesces with an unsent edit of
   * the same message, keeping that edit's compare-and-set base.
   */
  async editMessage(messageId: string, value: string | null): Promise<void> {
    const normalized = value !== null && value.trim() === '' ? null : value;
    await this.db.transaction(async tx => {
      const [m] = await tx.query(
        'SELECT edited_text FROM messages WHERE id = ?',
        [messageId],
      );
      if (!m) {
        throw new Error('message_not_found');
      }
      const existing = await this.latestOp(tx, messageId, ['edit_message']);
      if (existing && existing.state !== 'pending') {
        throw new Error('resolve_conflict_first');
      }
      const sending = existing !== null && this.inFlight.has(existing.id);
      // Being sent: the next edit builds on its value. Not sent yet: replace it, same base.
      const base = existing
        ? sending
          ? existing.value
          : existing.expected
        : str(m.edited_text);
      if (existing && !sending) {
        await tx.run('DELETE FROM pending_ops WHERE id = ?', [existing.id]);
      }
      if (normalized !== base) {
        await this.enqueue(tx, 'edit_message', messageId, normalized, base);
      }
      await this.refreshSearchText(tx, messageId);
    });
  }

  async renameConversation(
    conversationId: string,
    title: string | null,
  ): Promise<void> {
    const normalized = title !== null && title.trim() === '' ? null : title;
    await this.db.transaction(async tx => {
      const [c] = await tx.query(
        'SELECT title FROM conversations WHERE id = ?',
        [conversationId],
      );
      if (!c) {
        throw new Error('conversation_not_found');
      }
      const existing = await this.latestOp(tx, conversationId, [
        'rename_conversation',
      ]);
      if (existing && existing.state !== 'pending') {
        throw new Error('resolve_conflict_first');
      }
      const sending = existing !== null && this.inFlight.has(existing.id);
      const base = existing
        ? sending
          ? existing.value
          : existing.expected
        : str(c.title);
      if (existing && !sending) {
        await tx.run('DELETE FROM pending_ops WHERE id = ?', [existing.id]);
      }
      if (normalized !== base) {
        await this.enqueue(
          tx,
          'rename_conversation',
          conversationId,
          normalized,
          base,
        );
      }
    });
  }

  /** Bookmarks are idempotent on the server: only the final desired state is queued. */
  async setBookmark(messageId: string, bookmarked: boolean): Promise<void> {
    await this.db.transaction(async tx => {
      const [m] = await tx.query(
        `SELECT EXISTS (SELECT 1 FROM bookmarks WHERE message_id = ?) AS on_server,
           EXISTS (SELECT 1 FROM messages WHERE id = ?) AS known`,
        [messageId, messageId],
      );
      if (Number(m?.known) !== 1) {
        throw new Error('message_not_found');
      }
      const queued = await tx.query(
        "SELECT id, kind FROM pending_ops WHERE entity_id = ? AND kind IN ('bookmark_add', 'bookmark_remove') ORDER BY seq",
        [messageId],
      );
      let sending: string | null = null;
      for (const op of queued) {
        if (this.inFlight.has(String(op.id))) {
          sending = String(op.kind);
        } else {
          await tx.run('DELETE FROM pending_ops WHERE id = ?', [op.id]);
        }
      }
      // The state the server will have once any operation being sent completes.
      const serverWillHave =
        sending === null
          ? Number(m.on_server) === 1
          : sending === 'bookmark_add';
      if (serverWillHave !== bookmarked) {
        await this.enqueue(
          tx,
          bookmarked ? 'bookmark_add' : 'bookmark_remove',
          messageId,
          null,
          null,
        );
      }
    });
  }

  private async enqueue(
    tx: SqlExecutor,
    kind: PendingKind,
    entityId: string,
    value: string | null,
    expected: string | null,
  ) {
    await tx.run(
      `INSERT INTO pending_ops (id, kind, entity_id, payload, created_at)
       VALUES (?, ?, ?, ?, ?)`,
      [
        newId(),
        kind,
        entityId,
        JSON.stringify({ value, expected }),
        new Date().toISOString(),
      ],
    );
  }

  // --- used by the sync engine ------------------------------------------------------------

  /** The server confirmed an operation: store its result and drop the operation. */
  async completeOp(
    op: PendingOp,
    result: {
      message?: SyncMessage;
      conversation?: SyncConversation;
      bookmark?: SyncBookmark;
      bookmarkRemoved?: boolean;
    },
  ): Promise<void> {
    await this.db.transaction(async tx => {
      await tx.run('DELETE FROM pending_ops WHERE id = ?', [op.id]);
      if (result.message) {
        await this.upsertMessage(tx, result.message);
      }
      if (result.conversation) {
        await this.upsertConversation(tx, result.conversation);
      }
      if (result.bookmark) {
        await this.upsertBookmark(tx, result.bookmark);
      }
      if (result.bookmarkRemoved) {
        await this.removeBookmarkFor(tx, op.entityId);
      }
      if (op.kind === 'edit_message') {
        await this.refreshSearchText(tx, op.entityId);
      }
    });
  }

  async markOp(
    op: PendingOp,
    state: 'conflict' | 'rejected',
    conflict: ConflictInfo,
  ): Promise<void> {
    await this.db.transaction(async tx => {
      await tx.run(
        'UPDATE pending_ops SET state = ?, conflict = ?, attempts = attempts + 1 WHERE id = ?',
        [state, JSON.stringify(conflict), op.id],
      );
      if (op.kind === 'edit_message') {
        await this.refreshSearchText(tx, op.entityId);
      }
    });
  }

  /** The entity no longer exists on the server; the queued change cannot apply. */
  async dropOp(op: PendingOp): Promise<void> {
    await this.db.run('DELETE FROM pending_ops WHERE id = ?', [op.id]);
  }

  /**
   * Conflict resolution chosen by the user. `keep_mine` re-queues the user's value on top of
   * the server's current value; `use_server` discards the user's value.
   */
  async resolveConflict(
    opId: string,
    choice: 'keep_mine' | 'use_server',
  ): Promise<void> {
    await this.db.transaction(async tx => {
      const [row] = await tx.query('SELECT * FROM pending_ops WHERE id = ?', [
        opId,
      ]);
      if (!row) {
        return;
      }
      const op = rowToOp(row);
      const serverValue = op.conflict?.serverValue ?? null;
      if (choice === 'use_server' || op.value === serverValue) {
        await tx.run('DELETE FROM pending_ops WHERE id = ?', [op.id]);
        // Only a real conflict carries the server's current value. A rejected operation has
        // none (null), so the cached server row is left as it is instead of being blanked.
        if (
          op.state === 'conflict' &&
          op.kind === 'edit_message' &&
          op.conflict
        ) {
          await tx.run('UPDATE messages SET edited_text = ? WHERE id = ?', [
            serverValue,
            op.entityId,
          ]);
        } else if (
          op.state === 'conflict' &&
          op.kind === 'rename_conversation' &&
          op.conflict
        ) {
          await tx.run('UPDATE conversations SET title = ? WHERE id = ?', [
            serverValue,
            op.entityId,
          ]);
        }
      } else {
        await tx.run(
          "UPDATE pending_ops SET state = 'pending', conflict = NULL, payload = ? WHERE id = ?",
          [
            JSON.stringify({
              value: op.value,
              // Conflict: build on the server's current value. Rejected: retry on the same base.
              expected: op.state === 'conflict' ? serverValue : op.expected,
            }),
            op.id,
          ],
        );
      }
      if (op.kind === 'edit_message') {
        await this.refreshSearchText(tx, op.entityId);
      }
    });
  }
}

const TOMBSTONE_TABLES: Record<string, string> = {
  day_session: 'day_sessions',
  conversation: 'conversations',
  message: 'messages',
  bookmark: 'bookmarks',
  capture_gap: 'capture_gaps',
};

function toSummary(
  c: Record<string, SqlValue>,
  titles: Map<string, string | null>,
): ConversationSummary {
  const id = String(c.id);
  return {
    id,
    title: titles.has(id) ? titles.get(id) ?? null : str(c.title),
    local_date: String(c.local_date),
    timezone: String(c.timezone),
    status: String(c.status) as ConversationStatus,
    started_at: str(c.started_at),
    ended_at: str(c.ended_at),
    day_session_id: str(c.day_session_id),
    message_count:
      c.message_count === undefined ? undefined : Number(c.message_count),
  };
}
