import vectors from '../../shared/test-vectors/search-normalization.v1.json';
import {
  INITIAL_VIEW,
  MAX_LIVE_ITEMS,
  isAlertPhase,
  phaseOf,
  recordingReducer,
  type RecordingView,
} from '../src/domain/recording';
import {
  SEARCH_NORM_VERSION,
  normalizeSearchText,
} from '../src/domain/normalization';
import { displayText, isApproximateTiming } from '../src/domain/types';
import {
  IDLE_STATUS,
  type EngineStatus,
  type StreamEvent,
} from '../src/native/engineTypes';
import { parseEngineStatus, parseStreamEvent } from '../src/native/parse';
import {
  TEXT_PAIRS,
  contrastRatio,
  highContrast,
  standard,
} from '../src/ui/theme';

describe('search normalisation (shared vectors with the backend)', () => {
  it('uses the same version as the vectors', () => {
    expect(vectors.norm_version).toBe(SEARCH_NORM_VERSION);
  });
  it.each(vectors.vectors.map(v => [v.input, v.expected]))(
    '%j -> %j',
    (input, expected) => {
      expect(normalizeSearchText(input)).toBe(expected);
      expect(normalizeSearchText(normalizeSearchText(input))).toBe(expected);
    },
  );
});

describe('displayed text', () => {
  it('shows the edit when present and never alters the original', () => {
    const m = { original_text: 'hello', edited_text: null as string | null };
    expect(displayText(m)).toBe('hello');
    expect(displayText({ ...m, edited_text: 'Hello.' })).toBe('Hello.');
    expect(m.original_text).toBe('hello');
  });
  it('labels non-provider timing as approximate', () => {
    expect(isApproximateTiming('provider_offsets')).toBe(false);
    expect(isApproximateTiming('chunk_bracketed')).toBe(true);
  });
});

const status = (patch: Partial<EngineStatus>): EngineStatus => ({
  ...IDLE_STATUS,
  streamId: 's1',
  ...patch,
});
const stream = (event: StreamEvent) => ({ type: 'stream' as const, event });

function recordingView(): RecordingView {
  return recordingReducer(INITIAL_VIEW, {
    type: 'status',
    status: status({ captureState: 'capturing', connectivity: 'connected' }),
  });
}

const final = (id: string): StreamEvent => ({
  type: 'transcript.final',
  streamId: 's1',
  messageId: id,
  conversationId: 'c1',
  text: `text ${id}`,
  startedAt: '2026-11-26T10:00:00Z',
  endedAt: '2026-11-26T10:00:01Z',
  timestampSource: 'provider_offsets',
});

describe('recording projection', () => {
  it('maps engine state to phases', () => {
    expect(
      phaseOf(status({ captureState: 'capturing', connectivity: 'connected' })),
    ).toBe('recording');
    expect(
      phaseOf(
        status({ captureState: 'capturing', connectivity: 'reconnecting' }),
      ),
    ).toBe('reconnecting');
    expect(phaseOf(status({ captureState: 'paused' }))).toBe('paused');
  });

  it('treats a user pause as not alerting and an interruption as alerting', () => {
    const view = recordingView();
    const paused = recordingReducer(view, {
      type: 'status',
      status: status({ captureState: 'paused' }),
    });
    expect(isAlertPhase(paused.phase)).toBe(false);
    expect(paused.alertSeq).toBe(view.alertSeq);
    const interrupted = recordingReducer(view, {
      type: 'status',
      status: status({
        captureState: 'interrupted',
        interruption: 'os_interruption',
      }),
    });
    expect(isAlertPhase(interrupted.phase)).toBe(true);
    expect(interrupted.alertSeq).toBe(view.alertSeq + 1);
  });

  it('replaces the partial with the final and drops duplicate finals', () => {
    let view = recordingReducer(
      recordingView(),
      stream({ type: 'transcript.partial', streamId: 's1', text: 'hel' }),
    );
    expect(view.partial).toBe('hel');
    view = recordingReducer(view, stream(final('m1')));
    view = recordingReducer(view, stream(final('m1')));
    expect(view.partial).toBeNull();
    expect(view.timeline).toHaveLength(1);
  });

  it('clears the partial on pause and ignores events for another stream', () => {
    let view = recordingReducer(
      recordingView(),
      stream({ type: 'transcript.partial', streamId: 's1', text: 'x' }),
    );
    view = recordingReducer(view, {
      type: 'status',
      status: status({ captureState: 'paused' }),
    });
    expect(view.partial).toBeNull();
    const other = recordingReducer(
      view,
      stream({ ...final('m9'), streamId: 's2' } as StreamEvent),
    );
    expect(other.timeline).toHaveLength(0);
  });

  it('shows gaps inline, alerts once, and closes them without inventing text', () => {
    let view = recordingView();
    const opened: StreamEvent = {
      type: 'gap.opened',
      streamId: 's1',
      clientGapId: 'g1',
      reason: 'network_loss',
      startedAt: '2026-11-26T10:00:02Z',
    };
    view = recordingReducer(view, stream(opened));
    view = recordingReducer(view, stream(opened));
    expect(view.timeline).toHaveLength(1);
    expect(view.alertSeq).toBe(1);
    view = recordingReducer(
      view,
      stream({
        type: 'gap.closed',
        streamId: 's1',
        clientGapId: 'g1',
        endedAt: '2026-11-26T10:00:09Z',
      }),
    );
    const item = view.timeline[0];
    expect(item.kind === 'gap' && item.item.endedAt).toBe(
      '2026-11-26T10:00:09Z',
    );
  });

  it('bounds the in-memory timeline', () => {
    let view = recordingView();
    for (let i = 0; i < MAX_LIVE_ITEMS + 5; i++) {
      view = recordingReducer(view, stream(final(`m${i}`)));
    }
    expect(view.timeline).toHaveLength(MAX_LIVE_ITEMS);
  });
});

describe('native payload parsing', () => {
  it('rejects malformed status and events', () => {
    expect(
      parseEngineStatus({ captureState: 'flying', connectivity: 'connected' }),
    ).toBeNull();
    expect(
      parseStreamEvent({ type: 'transcript.final', streamId: 's1' }),
    ).toBeNull();
    expect(
      parseStreamEvent({
        type: 'gap.opened',
        streamId: 's1',
        clientGapId: 'g',
        reason: 'aliens',
        startedAt: 'x',
      }),
    ).toBeNull();
    expect(
      parseStreamEvent({ type: 'audio', streamId: 's1', bytes: [1, 2] }),
    ).toBeNull();
  });
  it('accepts well-formed payloads', () => {
    expect(
      parseEngineStatus({
        captureState: 'capturing',
        connectivity: 'connected',
        resumeRequiresUserAction: 'yes',
      }),
    ).toMatchObject({
      captureState: 'capturing',
      resumeRequiresUserAction: false,
    });
    expect(
      parseStreamEvent({ type: 'connectivity', status: 'offline' }),
    ).toEqual({ type: 'connectivity', status: 'offline' });
  });
});

describe('theme contrast', () => {
  it.each(TEXT_PAIRS)('standard %s on %s is at least 4.5:1', (fg, bg) => {
    expect(contrastRatio(standard[fg], standard[bg])).toBeGreaterThanOrEqual(
      4.5,
    );
  });
  it.each(TEXT_PAIRS)('high contrast %s on %s is at least 7:1', (fg, bg) => {
    expect(
      contrastRatio(highContrast[fg], highContrast[bg]),
    ).toBeGreaterThanOrEqual(7);
  });
});

describe('segment.opened', () => {
  it('parses the source and defaults unknown sources to automatic', () => {
    expect(
      parseStreamEvent({
        type: 'segment.opened',
        streamId: 's',
        conversationId: 'c',
        source: 'manual_segment',
      }),
    ).toEqual({
      type: 'segment.opened',
      streamId: 's',
      conversationId: 'c',
      source: 'manual_segment',
    });
    expect(
      parseStreamEvent({
        type: 'segment.opened',
        streamId: 's',
        conversationId: 'c',
        source: 'other',
      }),
    ).toMatchObject({ source: 'auto_segment' });
  });
});
