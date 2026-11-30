/**
 * Synchronisation (T3.6, design.md section 7): idempotent push of queued operations, then pull
 * by per-user revision cursor. Never discards queued operations on 401 or network failure;
 * conflicts are kept for the user to resolve and never silently overwritten (A4).
 */

import { ApiError, OfflineError, type ApiClient } from '../api/client';
import type { LocalStore, PendingOp } from '../store/LocalStore';

export type SyncOutcome =
  | { status: 'synced'; pushed: number; conflicts: number; dropped: number }
  | { status: 'offline' }
  | { status: 'unauthenticated' }
  | { status: 'error' };

/** Bounded so a misbehaving server can never loop the client forever. */
const MAX_PAGES_PER_SYNC = 200;

type PushResult = 'done' | 'conflict' | 'dropped' | 'stop';

export class SyncEngine {
  private running: Promise<SyncOutcome> | null = null;
  private readonly listeners = new Set<(outcome: SyncOutcome) => void>();

  constructor(
    private readonly store: LocalStore,
    private readonly api: ApiClient,
  ) {}

  subscribe(listener: (outcome: SyncOutcome) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  /** Single flight: concurrent callers share one run. */
  sync(): Promise<SyncOutcome> {
    if (!this.running) {
      this.running = this.run().finally(() => {
        this.running = null;
      });
      void this.running.then(outcome =>
        this.listeners.forEach(l => l(outcome)),
      );
    }
    return this.running;
  }

  private async run(): Promise<SyncOutcome> {
    try {
      let pushed = 0;
      let conflicts = 0;
      let dropped = 0;
      for (const op of await this.store.pendingOps()) {
        if (op.state !== 'pending') {
          continue;
        }
        const result = await this.push(op);
        if (result === 'stop') {
          break;
        }
        pushed += result === 'done' ? 1 : 0;
        conflicts += result === 'conflict' ? 1 : 0;
        dropped += result === 'dropped' ? 1 : 0;
      }
      await this.pull();
      return { status: 'synced', pushed, conflicts, dropped };
    } catch (e) {
      return classify(e);
    }
  }

  private async push(op: PendingOp): Promise<PushResult> {
    this.store.beginOp(op.id);
    try {
      switch (op.kind) {
        case 'edit_message': {
          const message = await this.api.editMessage(
            op.entityId,
            op.value,
            op.expected,
            op.id,
          );
          await this.store.completeOp(op, { message });
          return 'done';
        }
        case 'rename_conversation': {
          const conversation = await this.api.renameConversation(
            op.entityId,
            op.value,
            op.expected,
            op.id,
          );
          await this.store.completeOp(op, { conversation });
          return 'done';
        }
        case 'bookmark_add': {
          const bookmark = await this.api.putBookmark(op.entityId, op.id);
          await this.store.completeOp(op, { bookmark });
          return 'done';
        }
        case 'bookmark_remove': {
          await this.api.deleteBookmark(op.entityId, op.id);
          await this.store.completeOp(op, { bookmarkRemoved: true });
          return 'done';
        }
      }
    } catch (e) {
      if (!(e instanceof ApiError)) {
        throw e; // offline: stop, keep everything queued
      }
      if (e.status === 401 || e.status === 403 || e.status >= 500) {
        throw e; // keep the operation; retry on a later sync
      }
      if (e.code === 'edit_conflict' || e.code === 'rename_conflict') {
        const current = (e.extra.current ?? {}) as Record<string, unknown>;
        const serverValue =
          op.kind === 'edit_message' ? current.edited_text : current.title;
        await this.store.markOp(op, 'conflict', {
          code: e.code,
          serverValue: typeof serverValue === 'string' ? serverValue : null,
          originalText:
            typeof current.original_text === 'string'
              ? current.original_text
              : undefined,
        });
        return 'conflict';
      }
      if (e.status === 404) {
        if (op.kind === 'bookmark_remove') {
          await this.store.completeOp(op, { bookmarkRemoved: true });
          return 'done';
        }
        // Deleted elsewhere: the change has nothing to apply to (its tombstone follows).
        await this.store.dropOp(op);
        return 'dropped';
      }
      // Validation and other client errors: keep the user's text and show it as rejected.
      await this.store.markOp(op, 'rejected', {
        code: e.code,
        serverValue: null,
      });
      return 'conflict';
    } finally {
      this.store.endOp(op.id);
    }
  }

  private async pull(): Promise<void> {
    let cursor = await this.store.cursor();
    for (let page = 0; page < MAX_PAGES_PER_SYNC; page++) {
      let changes;
      try {
        changes = await this.api.syncChanges(cursor);
      } catch (e) {
        if (
          e instanceof ApiError &&
          e.code === 'cursor_expired' &&
          cursor !== 0
        ) {
          await this.store.resetForFullResync();
          cursor = 0;
          continue;
        }
        throw e;
      }
      await this.store.applyPage(changes);
      cursor = changes.next_cursor;
      if (!changes.has_more) {
        return;
      }
    }
  }
}

function classify(e: unknown): SyncOutcome {
  if (e instanceof OfflineError) {
    return { status: 'offline' };
  }
  if (e instanceof ApiError && e.status === 401) {
    return { status: 'unauthenticated' };
  }
  return { status: 'error' };
}
