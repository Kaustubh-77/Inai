/**
 * Typed contract of the native audio engine (architecture steering, "Native engine interface").
 *
 * The native engine (Kotlin on Android, Swift on iOS) owns permissions, capture, VAD, chunking,
 * the in-memory replay buffer and the WebSocket transport. No audio ever crosses into JavaScript:
 * JS receives state, stream and transcript events only, and its state is a projection of the
 * engine's authoritative state. JS may be suspended while capture continues.
 */

import type {
  AppLanguageCode,
  GapReason,
  TimestampSource,
} from '../domain/types';

export type PermissionState = 'granted' | 'denied' | 'blocked' | 'undetermined';

export type RecordingMode = 'specific' | 'full_day_hybrid';

/** What opened a Full-Day conversation: a VAD silence boundary or the user's New conversation. */
export type SegmentSource = 'auto_segment' | 'manual_segment';

export interface PlatformCapabilities {
  platform: 'android' | 'ios';
  osVersion: string;
  /** Whether capture can continue with the app in the background on this OS/build. */
  backgroundCapture: boolean;
  /** Whether capture can resume after an interruption without a user action. */
  autoResumeAfterInterruption: boolean;
  /** Whether the OS requires a notification permission for the recording notification. */
  requiresNotificationPermission: boolean;
  /** Whether a token can be refreshed natively (Firebase SDK) while JS is suspended. */
  nativeTokenRefresh: boolean;
  haptics: boolean;
}

export interface EngineConfig {
  /** wss:// URL of the backend stream endpoint. Never contains a token. */
  streamUrl: string;
  /** Audio format identifier from the provider adapter capabilities; never assumed. */
  audioFormat: string;
  /** Chunk duration; the engine uses a provisional value until T4.1 when omitted. */
  chunkDurationMs?: number;
  /** Full-Day pre-roll before speech (A7); provisional engine value when omitted. */
  preRollMs?: number;
}

export interface StartCaptureParams {
  mode: RecordingMode;
  /** Client-generated stream id (UUID). */
  streamId: string;
  /** Specific Conversation: the conversation to record into. Omitted in Full-Day mode. */
  conversationId?: string;
  /** Full-Day: the day from POST /v1/day-sessions; the server creates its conversations. */
  daySessionId?: string;
  language: AppLanguageCode;
  localDate: string;
  timezone: string;
  title?: string;
}

export type CaptureState =
  | 'idle'
  | 'starting'
  | 'capturing'
  | 'paused'
  | 'interrupted'
  | 'stopping'
  | 'stopped'
  | 'failed';

export type ConnectivityStatus =
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'offline';

export type InterruptionReason =
  | 'os_interruption'
  | 'permission_revoked'
  | 'route_change'
  | 'audio_focus_lost'
  | 'process_terminated'
  | 'auth_expired'
  | 'stream_expired'
  | 'stream_ended'
  | 'stream_already_active'
  | 'consent_required'
  | 'network_loss';

export interface EngineStatus {
  captureState: CaptureState;
  connectivity: ConnectivityStatus;
  streamId: string | null;
  conversationId: string | null;
  mode: RecordingMode | null;
  /** Set when captureState is 'interrupted' or 'failed'. */
  interruption: InterruptionReason | null;
  /** Whether the user must act to resume (for example Android while-in-use microphone rules). */
  resumeRequiresUserAction: boolean;
}

export type StreamEvent =
  | {
      type: 'transcript.partial';
      streamId: string;
      text: string;
    }
  | {
      type: 'transcript.final';
      streamId: string;
      messageId: string;
      conversationId: string;
      text: string;
      startedAt: string;
      endedAt: string;
      timestampSource: TimestampSource;
    }
  | {
      /** Full-Day: the server opened the next conversation on its first speech. */
      type: 'segment.opened';
      streamId: string;
      conversationId: string;
      source: SegmentSource;
    }
  | { type: 'stream.warning'; streamId: string; code: string }
  | {
      type: 'gap.opened';
      streamId: string;
      clientGapId: string;
      reason: GapReason;
      startedAt: string;
    }
  | {
      type: 'gap.closed';
      streamId: string;
      clientGapId: string;
      endedAt: string;
    }
  | { type: 'connectivity'; status: ConnectivityStatus }
  /** The native engine needs a fresh Firebase ID token (answer with updateAuthToken). */
  | { type: 'auth.token_required' };

export type Unsubscribe = () => void;

export interface NativeAudioEngine {
  readonly available: boolean;
  requestPermission(): Promise<PermissionState>;
  getPermissionState(): Promise<PermissionState>;
  getPlatformCapabilities(): Promise<PlatformCapabilities>;
  configureEngine(config: EngineConfig): Promise<void>;
  /** Lets JS re-attach to a capture that kept running while JS was suspended or restarted. */
  getEngineStatus(): Promise<EngineStatus>;
  startCapture(params: StartCaptureParams): Promise<void>;
  pauseCapture(): Promise<void>;
  resumeCapture(): Promise<void>;
  stopCapture(): Promise<void>;
  requestNewConversation(): Promise<void>;
  /** Fallback path while foregrounded when native token refresh is unavailable. */
  updateAuthToken(token: string): Promise<void>;
  subscribeToStateChanges(
    listener: (status: EngineStatus) => void,
  ): Unsubscribe;
  subscribeToStreamEvents(listener: (event: StreamEvent) => void): Unsubscribe;
}

export const IDLE_STATUS: EngineStatus = {
  captureState: 'idle',
  connectivity: 'offline',
  streamId: null,
  conversationId: null,
  mode: null,
  interruption: null,
  resumeRequiresUserAction: false,
};
