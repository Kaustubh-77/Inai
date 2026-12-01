/**
 * Lifecycle of the encrypted local store: opened for the signed-in account, closed when no one
 * is signed in, wiped on sign-out and account deletion (A12). If the store cannot be opened
 * with encryption the app runs online-only; it never opens an unencrypted database.
 */

import type { ApiClient } from '../api/client';
import { SyncEngine } from '../sync/SyncEngine';
import {
  LocalStoreUnavailableError,
  type LocalStoreFailure,
  type SqlDriver,
} from './driver';
import { LocalStore } from './LocalStore';

export type LocalDataState =
  | { status: 'closed' }
  | { status: 'opening' }
  | {
      status: 'ready';
      store: LocalStore;
      sync: SyncEngine;
      /** The previous store could not be decrypted and was discarded (data re-downloads). */
      wasReset: boolean;
    }
  | { status: 'unavailable'; reason: LocalStoreFailure | 'error' };

export class LocalData {
  private current: LocalDataState = { status: 'closed' };
  private owner: string | null = null;
  private readonly listeners = new Set<(state: LocalDataState) => void>();

  constructor(
    private readonly api: ApiClient,
    private readonly openDriver: () => Promise<SqlDriver>,
    private readonly destroyStore: () => Promise<void>,
  ) {}

  get state(): LocalDataState {
    return this.current;
  }

  subscribe(listener: (state: LocalDataState) => void): () => void {
    this.listeners.add(listener);
    listener(this.current);
    return () => this.listeners.delete(listener);
  }

  private set(state: LocalDataState) {
    this.current = state;
    this.listeners.forEach(l => l(state));
  }

  async openFor(uid: string): Promise<void> {
    if (this.owner === uid && this.current.status !== 'closed') {
      return;
    }
    this.close();
    this.owner = uid;
    this.set({ status: 'opening' });
    let wasReset = false;
    let driver: SqlDriver;
    try {
      driver = await this.openDriver();
    } catch (e) {
      if (
        e instanceof LocalStoreUnavailableError &&
        e.reason === 'unreadable'
      ) {
        // The key no longer matches (for example after a restore): the old file is useless.
        // Discard it and start an empty encrypted store; nothing is opened without encryption.
        try {
          await this.destroyStore();
          driver = await this.openDriver();
          wasReset = true;
        } catch (again) {
          this.fail(again);
          return;
        }
      } else {
        this.fail(e);
        return;
      }
    }
    if (this.owner !== uid) {
      driver.close(); // signed out or switched while opening
      return;
    }
    try {
      const store = await LocalStore.open(driver, uid);
      const sync = new SyncEngine(store, this.api);
      this.set({ status: 'ready', store, sync, wasReset });
      void sync.sync();
    } catch (e) {
      driver.close();
      this.fail(e);
    }
  }

  private fail(e: unknown) {
    this.set({
      status: 'unavailable',
      reason: e instanceof LocalStoreUnavailableError ? e.reason : 'error',
    });
  }

  close(): void {
    if (this.current.status === 'ready') {
      this.current.store.close();
    }
    this.owner = null;
    this.set({ status: 'closed' });
  }

  /** Operations that would be lost by signing out now. */
  async unsyncedCount(): Promise<number> {
    return this.current.status === 'ready'
      ? this.current.store.unsyncedCount()
      : 0;
  }

  /** Sign-out and account deletion: delete the database and its key. */
  async wipe(): Promise<void> {
    const state = this.current;
    this.owner = null;
    this.set({ status: 'closed' });
    if (state.status === 'ready') {
      // No sync may write into the store while (or after) it is deleted.
      await state.sync.stop();
      await state.store.wipe();
    } else {
      await this.destroyStore();
    }
  }
}
