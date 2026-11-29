/**
 * Recording projection (T3.3). The native engine is authoritative; this reducer only projects
 * its status and stream events into what the UI shows. It holds partial captions in memory and
 * never persists them.
 */

import type {
  EngineStatus,
  InterruptionReason,
  SegmentSource,
  StreamEvent,
} from '../native/engineTypes';
import { IDLE_STATUS } from '../native/engineTypes';
import type { GapReason, TimestampSource } from './types';

export interface LiveFinal {
  messageId: string;
  conversationId: string;
  text: string;
  startedAt: string;
  endedAt: string;
  timestampSource: TimestampSource;
}

export interface LiveGap {
  clientGapId: string;
  reason: GapReason;
  startedAt: string;
  endedAt: string | null;
}

/** Full-Day: where the server opened the next conversation of the day. */
export interface LiveSegment {
  conversationId: string;
  source: SegmentSource;
  /** The first conversation of this recording (no boundary before it). */
  first: boolean;
}

export type TimelineItem =
  | { kind: 'final'; item: LiveFinal }
  | { kind: 'gap'; item: LiveGap }
  | { kind: 'segment'; item: LiveSegment };

/** Stable list key for a timeline item. */
export function timelineKey(item: TimelineItem): string {
  switch (item.kind) {
    case 'final':
      return `final:${item.item.messageId}`;
    case 'gap':
      return `gap:${item.item.clientGapId}`;
    case 'segment':
      return `segment:${item.item.conversationId}`;
  }
}

export type RecordingPhase =
  | 'idle'
  | 'starting'
  | 'recording'
  | 'paused'
  | 'interrupted'
  | 'reconnecting'
  | 'stopping'
  | 'stopped'
  | 'failed';

export interface RecordingView {
  engine: EngineStatus;
  phase: RecordingPhase;
  /** Provisional caption for the current utterance. In memory only. */
  partial: string | null;
  timeline: TimelineItem[];
  warning: string | null;
  /** Monotonic counter so the UI can trigger a haptic/visual alert once per new problem. */
  alertSeq: number;
}

export const INITIAL_VIEW: RecordingView = {
  engine: IDLE_STATUS,
  phase: 'idle',
  partial: null,
  timeline: [],
  warning: null,
  alertSeq: 0,
};

/** Bound on in-memory live items; older items remain available from the server/local store. */
export const MAX_LIVE_ITEMS = 500;

export function phaseOf(status: EngineStatus): RecordingPhase {
  switch (status.captureState) {
    case 'idle':
      return 'idle';
    case 'starting':
      return 'starting';
    case 'capturing':
      // Capture continues while the transport reconnects; the replay buffer covers short losses.
      return status.connectivity === 'connected' ? 'recording' : 'reconnecting';
    case 'paused':
      return 'paused';
    case 'interrupted':
      return 'interrupted';
    case 'stopping':
      return 'stopping';
    case 'stopped':
      return 'stopped';
    case 'failed':
      return 'failed';
  }
}

/** A user pause is not a problem; interruptions and failures are, and must be signalled. */
export function isAlertPhase(phase: RecordingPhase): boolean {
  return (
    phase === 'interrupted' || phase === 'failed' || phase === 'reconnecting'
  );
}

export function isActivePhase(phase: RecordingPhase): boolean {
  return phase !== 'idle' && phase !== 'stopped' && phase !== 'failed';
}

export type RecordingAction =
  | { type: 'status'; status: EngineStatus }
  | { type: 'stream'; event: StreamEvent }
  | { type: 'reset' };

function bounded(items: TimelineItem[]): TimelineItem[] {
  return items.length > MAX_LIVE_ITEMS
    ? items.slice(items.length - MAX_LIVE_ITEMS)
    : items;
}

function forCurrentStream(view: RecordingView, streamId: string): boolean {
  return view.engine.streamId === null || view.engine.streamId === streamId;
}

export function recordingReducer(
  view: RecordingView,
  action: RecordingAction,
): RecordingView {
  switch (action.type) {
    case 'reset':
      return INITIAL_VIEW;
    case 'status': {
      const phase = phaseOf(action.status);
      const newProblem = isAlertPhase(phase) && !isAlertPhase(view.phase);
      const streamChanged =
        action.status.streamId !== null &&
        action.status.streamId !== view.engine.streamId;
      return {
        ...view,
        engine: action.status,
        phase,
        // A partial never survives a pause, interruption or stream change.
        partial: phase === 'recording' && !streamChanged ? view.partial : null,
        alertSeq: newProblem ? view.alertSeq + 1 : view.alertSeq,
      };
    }
    case 'stream':
      return applyStreamEvent(view, action.event);
  }
}

function applyStreamEvent(
  view: RecordingView,
  event: StreamEvent,
): RecordingView {
  if (event.type === 'auth.token_required') {
    return view; // handled by the token bridge, not the UI
  }
  if (event.type === 'connectivity') {
    return recordingReducer(view, {
      type: 'status',
      status: { ...view.engine, connectivity: event.status },
    });
  }
  if (!forCurrentStream(view, event.streamId)) {
    return view;
  }
  switch (event.type) {
    case 'transcript.partial':
      return { ...view, partial: event.text };
    case 'transcript.final': {
      const duplicate = view.timeline.some(
        t => t.kind === 'final' && t.item.messageId === event.messageId,
      );
      if (duplicate) {
        return { ...view, partial: null };
      }
      const item: LiveFinal = {
        messageId: event.messageId,
        conversationId: event.conversationId,
        text: event.text,
        startedAt: event.startedAt,
        endedAt: event.endedAt,
        timestampSource: event.timestampSource,
      };
      return {
        ...view,
        partial: null,
        timeline: bounded([...view.timeline, { kind: 'final', item }]),
      };
    }
    case 'gap.opened': {
      if (
        view.timeline.some(
          t => t.kind === 'gap' && t.item.clientGapId === event.clientGapId,
        )
      ) {
        return view;
      }
      const gap: LiveGap = {
        clientGapId: event.clientGapId,
        reason: event.reason,
        startedAt: event.startedAt,
        endedAt: null,
      };
      return {
        ...view,
        partial: null,
        timeline: bounded([...view.timeline, { kind: 'gap', item: gap }]),
        alertSeq: view.alertSeq + 1,
      };
    }
    case 'gap.closed':
      return {
        ...view,
        timeline: view.timeline.map(t =>
          t.kind === 'gap' && t.item.clientGapId === event.clientGapId
            ? { kind: 'gap', item: { ...t.item, endedAt: event.endedAt } }
            : t,
        ),
      };
    case 'stream.warning':
      return { ...view, warning: event.code, alertSeq: view.alertSeq + 1 };
    case 'segment.opened': {
      const segments = view.timeline.filter(t => t.kind === 'segment');
      if (
        segments.some(
          t =>
            t.kind === 'segment' &&
            t.item.conversationId === event.conversationId,
        )
      ) {
        return view;
      }
      const item: LiveSegment = {
        conversationId: event.conversationId,
        source: event.source,
        first: segments.length === 0,
      };
      return {
        ...view,
        timeline: bounded([...view.timeline, { kind: 'segment', item }]),
      };
    }
  }
}

/** i18n key for an interruption, so the banner explains what happened in plain words. */
export function interruptionKey(reason: InterruptionReason | null): string {
  return reason ? `interruption.${reason}` : 'interruption.unknown';
}
