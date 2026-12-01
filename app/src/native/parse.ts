/**
 * Runtime validation of payloads arriving from the native bridge. Native code is a trust
 * boundary for typing purposes: malformed events are dropped rather than cast.
 */

import type { GapReason, TimestampSource } from '../domain/types';
import type {
  CaptureState,
  ConnectivityStatus,
  EngineStatus,
  InterruptionReason,
  PermissionState,
  RecordingMode,
  StreamEvent,
} from './engineTypes';

type Raw = Record<string, unknown>;

const CAPTURE_STATES: ReadonlySet<string> = new Set<CaptureState>([
  'idle',
  'starting',
  'capturing',
  'paused',
  'interrupted',
  'stopping',
  'stopped',
  'failed',
]);
const CONNECTIVITY: ReadonlySet<string> = new Set<ConnectivityStatus>([
  'connecting',
  'connected',
  'reconnecting',
  'offline',
]);
const INTERRUPTIONS: ReadonlySet<string> = new Set<InterruptionReason>([
  'os_interruption',
  'permission_revoked',
  'route_change',
  'audio_focus_lost',
  'process_terminated',
  'auth_expired',
  'stream_expired',
  'stream_ended',
  'stream_already_active',
  'consent_required',
  'network_loss',
]);
const PERMISSIONS: ReadonlySet<string> = new Set<PermissionState>([
  'granted',
  'denied',
  'blocked',
  'undetermined',
]);
const GAP_REASONS: ReadonlySet<string> = new Set([
  'os_interruption',
  'network_loss',
  'permission_revoked',
  'route_change',
  'process_terminated',
  'auth_expired',
  'provider_error',
  'unknown',
]);
const TIMESTAMP_SOURCES: ReadonlySet<string> = new Set([
  'provider_offsets',
  'chunk_bracketed',
  'server_received',
]);

function isObject(value: unknown): value is Raw {
  return typeof value === 'object' && value !== null;
}

function str(raw: Raw, key: string): string | null {
  const value = raw[key];
  return typeof value === 'string' ? value : null;
}

function member<T extends string>(
  set: ReadonlySet<string>,
  value: string | null,
): T | null {
  return value !== null && set.has(value) ? (value as T) : null;
}

export function parsePermission(value: unknown): PermissionState {
  return (
    member<PermissionState>(
      PERMISSIONS,
      typeof value === 'string' ? value : null,
    ) ?? 'denied'
  );
}

export function parseEngineStatus(value: unknown): EngineStatus | null {
  if (!isObject(value)) {
    return null;
  }
  const captureState = member<CaptureState>(
    CAPTURE_STATES,
    str(value, 'captureState'),
  );
  const connectivity = member<ConnectivityStatus>(
    CONNECTIVITY,
    str(value, 'connectivity'),
  );
  if (captureState === null || connectivity === null) {
    return null;
  }
  const mode = str(value, 'mode');
  return {
    captureState,
    connectivity,
    streamId: str(value, 'streamId'),
    conversationId: str(value, 'conversationId'),
    mode:
      mode === 'specific' || mode === 'full_day_hybrid'
        ? (mode as RecordingMode)
        : null,
    interruption: member<InterruptionReason>(
      INTERRUPTIONS,
      str(value, 'interruption'),
    ),
    resumeRequiresUserAction: value.resumeRequiresUserAction === true,
  };
}

export function parseStreamEvent(value: unknown): StreamEvent | null {
  if (!isObject(value)) {
    return null;
  }
  const type = str(value, 'type');
  const streamId = str(value, 'streamId');
  if (type === 'auth.token_required') {
    return { type };
  }
  if (type === 'connectivity') {
    const status = member<ConnectivityStatus>(
      CONNECTIVITY,
      str(value, 'status'),
    );
    return status ? { type, status } : null;
  }
  if (streamId === null) {
    return null;
  }
  switch (type) {
    case 'transcript.partial': {
      const text = str(value, 'text');
      return text === null ? null : { type, streamId, text };
    }
    case 'transcript.final': {
      const messageId = str(value, 'messageId');
      const conversationId = str(value, 'conversationId');
      const text = str(value, 'text');
      const startedAt = str(value, 'startedAt');
      const endedAt = str(value, 'endedAt');
      const timestampSource = member<TimestampSource>(
        TIMESTAMP_SOURCES,
        str(value, 'timestampSource'),
      );
      if (
        messageId === null ||
        conversationId === null ||
        text === null ||
        startedAt === null ||
        endedAt === null ||
        timestampSource === null
      ) {
        return null;
      }
      return {
        type,
        streamId,
        messageId,
        conversationId,
        text,
        startedAt,
        endedAt,
        timestampSource,
      };
    }
    case 'segment.opened': {
      const conversationId = str(value, 'conversationId');
      const source = str(value, 'source');
      return conversationId === null
        ? null
        : {
            type,
            streamId,
            conversationId,
            source:
              source === 'manual_segment' ? 'manual_segment' : 'auto_segment',
          };
    }
    case 'stream.warning': {
      const code = str(value, 'code');
      return code === null ? null : { type, streamId, code };
    }
    case 'gap.opened': {
      const clientGapId = str(value, 'clientGapId');
      const reason = member<GapReason>(GAP_REASONS, str(value, 'reason'));
      const startedAt = str(value, 'startedAt');
      if (clientGapId === null || startedAt === null || reason === null) {
        return null;
      }
      return { type, streamId, clientGapId, reason, startedAt };
    }
    case 'gap.closed': {
      const clientGapId = str(value, 'clientGapId');
      const endedAt = str(value, 'endedAt');
      return clientGapId === null || endedAt === null
        ? null
        : { type, streamId, clientGapId, endedAt };
    }
    default:
      return null;
  }
}
