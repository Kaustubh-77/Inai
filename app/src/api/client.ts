/**
 * REST client for the Inai backend (`/v1`). Every request carries a Firebase ID token in the
 * Authorization header, never in the URL. Errors follow the server's problem-details model.
 * Response bodies are never logged.
 */

import type {
  ConversationSummary,
  DayGroup,
  LanguageList,
  CaptureGap,
  TranscriptMessage,
} from '../domain/types';

export type TokenProvider = () => Promise<string | null>;

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly title: string,
    /** Extra problem-details members (for example the open day's id on day_already_open). */
    readonly extra: Readonly<Record<string, unknown>> = {},
  ) {
    super(code);
    this.name = 'ApiError';
  }
}

/** Network failure or timeout: the caller shows the offline state. */
export class OfflineError extends Error {
  constructor() {
    super('offline');
    this.name = 'OfflineError';
  }
}

export interface RequiredNotice {
  type: string;
  version: string;
  accepted: boolean;
}

export interface ConsentState {
  required: RequiredNotice[];
  complete: boolean;
}

export interface Me {
  id: string;
  consents: ConsentState;
}

/** Validates the consent payload; anything malformed counts as "not acknowledged". */
export function parseConsents(value: unknown): ConsentState {
  const raw = (value ?? {}) as Record<string, unknown>;
  const list = Array.isArray(raw.required) ? raw.required : [];
  const required: RequiredNotice[] = [];
  for (const item of list as Array<Record<string, unknown>>) {
    if (typeof item?.type === 'string' && typeof item.version === 'string') {
      required.push({
        type: item.type,
        version: item.version,
        accepted: item.accepted === true,
      });
    }
  }
  return {
    required,
    complete: raw.complete === true && required.every(n => n.accepted),
  };
}

function parseMe(value: unknown): Me {
  const raw = (value ?? {}) as Record<string, unknown>;
  return {
    id: typeof raw.id === 'string' ? raw.id : '',
    consents: parseConsents(raw.consents),
  };
}

export interface ConversationDetail extends ConversationSummary {
  messages: TranscriptMessage[];
  gaps: CaptureGap[];
  next_cursor: string | null;
}

export interface ActiveStream {
  client_stream_id: string;
  status: 'active' | 'paused' | 'reconnect_pending';
  conversation_id: string | null;
  paused_at: string | null;
}

export interface NewConversation {
  id: string;
  local_date: string;
  timezone: string;
  title?: string;
}

export type DayStatus = 'active' | 'paused' | 'interrupted' | 'completed';

export interface DaySession {
  id: string;
  local_date: string;
  timezone: string;
  status: DayStatus;
  started_at: string | null;
  ended_at: string | null;
}

export interface DaySessionDetail extends DaySession {
  conversations: Array<
    ConversationSummary & {
      segment_order: number | null;
      message_count: number;
    }
  >;
}

/** Rows of `GET /v1/sync/changes` (server snake_case, as sent). */
export interface SyncDay {
  id: string;
  local_date: string;
  timezone: string;
  status: string;
  started_at: string | null;
  ended_at: string | null;
  sync_rev: number;
}

export interface SyncConversation {
  id: string;
  day_session_id: string | null;
  local_date: string;
  timezone: string;
  title: string | null;
  source: string;
  status: string;
  language: string | null;
  started_at: string | null;
  ended_at: string | null;
  sync_rev: number;
}

export interface SyncMessage {
  id: string;
  conversation_id: string;
  stream_id: string | null;
  original_text: string;
  edited_text: string | null;
  edited_at: string | null;
  language: string | null;
  started_at: string | null;
  ended_at: string | null;
  timestamp_source: string;
  sync_rev: number;
}

export interface SyncBookmark {
  id: string;
  message_id: string;
  note: string | null;
  sync_rev: number;
}

export interface SyncGap {
  id: string;
  conversation_id: string | null;
  day_session_id: string | null;
  stream_id: string | null;
  reason: string;
  started_at: string;
  start_estimated: boolean;
  ended_at: string | null;
  end_estimated: boolean;
  sync_rev: number;
}

export interface SyncTombstone {
  entity_type: string;
  entity_id: string;
  merged_into_id: string | null;
  sync_rev: number;
}

export interface SyncPage {
  day_sessions: SyncDay[];
  conversations: SyncConversation[];
  messages: SyncMessage[];
  bookmarks: SyncBookmark[];
  capture_gaps: SyncGap[];
  tombstones: SyncTombstone[];
  next_cursor: number;
  has_more: boolean;
}

export interface ApiClientOptions {
  baseUrl: string;
  getToken: TokenProvider;
  fetchImpl?: typeof fetch;
  timeoutMs?: number;
}

function uuid(): string {
  // RFC 4122 v4 from Math.random is acceptable for idempotency keys and client ids, which are
  // identifiers, not secrets. crypto.randomUUID is preferred where the runtime provides it.
  const c = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  if (c?.randomUUID) {
    return c.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, ch => {
    const r = (Math.random() * 16) | 0;
    return (ch === 'x' ? r : (r & 0x3) | 0x8).toString(16);
  });
}

export const newId = uuid;

export class ApiClient {
  private readonly fetchImpl: typeof fetch;
  private readonly timeoutMs: number;

  constructor(private readonly options: ApiClientOptions) {
    this.fetchImpl = options.fetchImpl ?? fetch;
    this.timeoutMs = options.timeoutMs ?? 15000;
  }

  private async request<T>(
    method: string,
    path: string,
    body?: unknown,
    idempotencyKey?: string,
  ): Promise<T> {
    const token = await this.options.getToken();
    if (!token) {
      throw new ApiError(401, 'unauthenticated', 'Authentication required');
    }
    const headers: Record<string, string> = {
      Accept: 'application/json',
      Authorization: `Bearer ${token}`,
    };
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
    }
    if (idempotencyKey) {
      headers['Idempotency-Key'] = idempotencyKey;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    let response: Response;
    try {
      response = await this.fetchImpl(`${this.options.baseUrl}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });
    } catch {
      throw new OfflineError();
    } finally {
      clearTimeout(timer);
    }
    if (!response.ok) {
      let code = 'http_error';
      let title = `HTTP ${response.status}`;
      let extra: Record<string, unknown> = {};
      try {
        const problem = (await response.json()) as Record<string, unknown>;
        if (problem && typeof problem === 'object') {
          extra = problem;
        }
        if (typeof problem.code === 'string') {
          code = problem.code;
        }
        if (typeof problem.title === 'string') {
          title = problem.title;
        }
      } catch {
        // Non-JSON error body: keep the generic code.
      }
      throw new ApiError(response.status, code, title, extra);
    }
    if (response.status === 204) {
      return undefined as T;
    }
    return (await response.json()) as T;
  }

  languages(): Promise<LanguageList> {
    return this.request('GET', '/v1/languages');
  }

  /** The signed-in account, including which notices still need acknowledgement. */
  async me(): Promise<Me> {
    return parseMe(await this.request<unknown>('GET', '/v1/me'));
  }

  /** Records acknowledgement of the notice versions the user was shown (idempotent). */
  async acceptConsents(
    notices: ReadonlyArray<{ type: string; version: string }>,
    locale: string | null,
  ): Promise<ConsentState> {
    const body = {
      consents: notices.map(n => ({
        type: n.type,
        notice_version: n.version,
        locale,
      })),
    };
    return parseConsents(
      await this.request<unknown>('POST', '/v1/consents', body),
    );
  }

  /**
   * Deletes the account: all server data and the identity-provider user. A 503
   * `account_deletion_incomplete` means the data is gone but the sign-in account still exists;
   * retrying finishes it.
   */
  deleteAccount(): Promise<void> {
    return this.request('DELETE', '/v1/me');
  }

  createConversation(input: NewConversation): Promise<ConversationSummary> {
    return this.request('POST', '/v1/conversations', input, uuid());
  }

  conversation(id: string, cursor?: string): Promise<ConversationDetail> {
    const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : '';
    return this.request(
      'GET',
      `/v1/conversations/${encodeURIComponent(id)}${query}`,
    );
  }

  async history(from: string, to: string): Promise<DayGroup[]> {
    const result = await this.request<{ days: unknown }>(
      'GET',
      `/v1/day-sessions?from=${encodeURIComponent(
        from,
      )}&to=${encodeURIComponent(to)}`,
    );
    return groupHistory(result.days);
  }

  createDay(input: {
    id: string;
    local_date: string;
    timezone: string;
  }): Promise<DaySession> {
    return this.request('POST', '/v1/day-sessions', input, uuid());
  }

  /**
   * Starts a day, or returns the day that is already open (at most one per user), so an
   * interrupted day continues instead of failing.
   */
  async openDay(input: {
    id: string;
    local_date: string;
    timezone: string;
  }): Promise<{ dayId: string; resumed: boolean }> {
    try {
      const day = await this.createDay(input);
      return { dayId: day.id, resumed: false };
    } catch (e) {
      const open = e instanceof ApiError ? e.extra.day_session_id : undefined;
      if (
        e instanceof ApiError &&
        e.code === 'day_already_open' &&
        typeof open === 'string'
      ) {
        return { dayId: open, resumed: true };
      }
      throw e;
    }
  }

  day(id: string): Promise<DaySessionDetail> {
    return this.request('GET', `/v1/day-sessions/${encodeURIComponent(id)}`);
  }

  endDay(id: string): Promise<DaySession> {
    return this.request(
      'POST',
      `/v1/day-sessions/${encodeURIComponent(id)}/end`,
      undefined,
      uuid(),
    );
  }

  syncChanges(cursor: number): Promise<SyncPage> {
    return this.request('GET', `/v1/sync/changes?cursor=${cursor}`);
  }

  /** Compare-and-set edit: `expected` is the edited text this device last saw (A4). */
  editMessage(
    id: string,
    editedText: string | null,
    expected: string | null,
    idempotencyKey: string,
  ): Promise<SyncMessage> {
    return this.request(
      'PATCH',
      `/v1/transcript-messages/${encodeURIComponent(id)}`,
      { edited_text: editedText, expected_edited_text: expected },
      idempotencyKey,
    );
  }

  renameConversation(
    id: string,
    title: string | null,
    expected: string | null,
    idempotencyKey: string,
  ): Promise<SyncConversation> {
    return this.request(
      'PATCH',
      `/v1/conversations/${encodeURIComponent(id)}`,
      { title, expected_title: expected },
      idempotencyKey,
    );
  }

  putBookmark(
    messageId: string,
    idempotencyKey: string,
  ): Promise<SyncBookmark> {
    return this.request(
      'PUT',
      `/v1/transcript-messages/${encodeURIComponent(messageId)}/bookmark`,
      {},
      idempotencyKey,
    );
  }

  deleteBookmark(messageId: string, idempotencyKey: string): Promise<void> {
    return this.request(
      'DELETE',
      `/v1/transcript-messages/${encodeURIComponent(messageId)}/bookmark`,
      undefined,
      idempotencyKey,
    );
  }

  async activeStream(): Promise<ActiveStream | null> {
    const result = await this.request<{ stream: ActiveStream | null }>(
      'GET',
      '/v1/streams/active',
    );
    return result.stream;
  }

  endPausedStream(clientStreamId: string): Promise<{ outcome: string }> {
    return this.request(
      'POST',
      `/v1/streams/${encodeURIComponent(clientStreamId)}/end`,
      undefined,
      uuid(),
    );
  }
}

/** Validates the server's day history shape (newest first, as returned). */
export function groupHistory(days: unknown): DayGroup[] {
  if (!Array.isArray(days)) {
    return [];
  }
  const result: DayGroup[] = [];
  for (const day of days as Array<Record<string, unknown>>) {
    if (typeof day.local_date !== 'string') {
      continue;
    }
    result.push({
      local_date: day.local_date,
      day_sessions: Array.isArray(day.day_sessions)
        ? (day.day_sessions as DayGroup['day_sessions'])
        : [],
      conversations: Array.isArray(day.conversations)
        ? (day.conversations as ConversationSummary[])
        : [],
    });
  }
  return result;
}
