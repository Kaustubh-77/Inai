/**
 * Shared domain types mirroring the backend API (design.md sections 4, 10 and 12).
 * Field names follow the server's snake_case payloads so rows round-trip without mapping.
 */

export type AppLanguageCode = 'ta' | 'te' | 'kn' | 'ml' | 'hi' | 'en';

export type LanguageStatus = 'verified_streaming' | 'verified_limited';

export interface Language {
  code: AppLanguageCode;
  display_name_native: string;
  display_name_en: string;
  status: LanguageStatus;
  limitations: string | null;
}

export interface LanguageList {
  languages: Language[];
  /** False when no language is verified: recording is disabled with an explanation. */
  recording_available: boolean;
  /** Audio formats accepted by the active provider adapter; the engine never assumes one. */
  audio_formats?: string[];
}

export type TimestampSource =
  | 'provider_offsets'
  | 'chunk_bracketed'
  | 'server_received';

export interface TranscriptMessage {
  id: string;
  stream_id: string;
  /** Server-computed displayed text (edited_text ?? original_text). */
  text: string;
  original_text: string;
  edited_text: string | null;
  edited_at: string | null;
  language: string | null;
  started_at: string | null;
  ended_at: string | null;
  timestamp_source: TimestampSource;
  confidence: number | null;
  sync_rev: number;
}

export type GapReason =
  | 'os_interruption'
  | 'network_loss'
  | 'permission_revoked'
  | 'route_change'
  | 'process_terminated'
  | 'auth_expired'
  | 'provider_error'
  | 'unknown';

export interface CaptureGap {
  id: string;
  reason: GapReason;
  started_at: string;
  start_estimated: boolean;
  ended_at: string | null;
  end_estimated: boolean;
  stream_id: string;
}

export type ConversationStatus = 'active' | 'paused' | 'interrupted' | 'ended';

export interface ConversationSummary {
  id: string;
  title: string | null;
  local_date: string;
  timezone: string;
  status: ConversationStatus;
  started_at: string | null;
  ended_at: string | null;
  day_session_id: string | null;
  message_count?: number;
}

export interface DaySessionSummary {
  id: string;
  timezone: string;
  status: string;
  started_at: string | null;
  ended_at: string | null;
  conversations: ConversationSummary[];
}

export interface DayGroup {
  local_date: string;
  day_sessions: DaySessionSummary[];
  /** Standalone (Specific Conversation) conversations dated this day. */
  conversations: ConversationSummary[];
}

/** The text a user sees: their correction if present, otherwise the original (never altered). */
export function displayText(
  message: Pick<TranscriptMessage, 'original_text' | 'edited_text'>,
): string {
  return message.edited_text ?? message.original_text;
}

export function isEdited(
  message: Pick<TranscriptMessage, 'edited_text'>,
): boolean {
  return message.edited_text !== null;
}

/** Timing is exact only when it came from provider offsets; otherwise it is labelled approximate. */
export function isApproximateTiming(source: TimestampSource): boolean {
  return source !== 'provider_offsets';
}
