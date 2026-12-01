/**
 * Projects the native engine into React state. On mount it re-attaches to any capture that kept
 * running while JS was suspended or restarted (`getEngineStatus`), then follows engine events.
 * New problems (interruption, reconnecting, gap, warning) trigger a haptic pattern once; the
 * banner itself stays visible while the problem lasts.
 */

import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { AccessibilityInfo, Vibration } from 'react-native';

import {
  INITIAL_VIEW,
  isActivePhase,
  recordingReducer,
  type RecordingView,
} from '../domain/recording';
import type {
  NativeAudioEngine,
  StartCaptureParams,
} from '../native/engineTypes';

/** Distinct, repeated pattern so an alert is noticeable without sound. */
export const ALERT_VIBRATION = [0, 400, 200, 400, 200, 400];

export interface RecordingControls {
  view: RecordingView;
  busy: boolean;
  error: string | null;
  start: (params: StartCaptureParams) => Promise<void>;
  pause: () => Promise<void>;
  resume: () => Promise<void>;
  stop: () => Promise<void>;
  newConversation: () => Promise<void>;
}

export function useRecording(
  engine: NativeAudioEngine,
  options: { announceFinals: boolean; haptics: boolean },
): RecordingControls {
  const [view, dispatch] = useReducer(recordingReducer, INITIAL_VIEW);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const lastAlert = useRef(0);
  const announced = useRef(new Set<string>());
  const optionsRef = useRef(options);
  optionsRef.current = options;

  useEffect(() => {
    let cancelled = false;
    engine
      .getEngineStatus()
      .then(status => {
        if (!cancelled) {
          dispatch({ type: 'status', status });
        }
      })
      .catch(() => undefined);
    const offState = engine.subscribeToStateChanges(status =>
      dispatch({ type: 'status', status }),
    );
    const offStream = engine.subscribeToStreamEvents(event => {
      dispatch({ type: 'stream', event });
      if (
        event.type === 'transcript.final' &&
        optionsRef.current.announceFinals &&
        !announced.current.has(event.messageId)
      ) {
        announced.current.add(event.messageId);
        // Finals only, politely; partials are never announced.
        AccessibilityInfo.announceForAccessibilityWithOptions?.(event.text, {
          queue: true,
        });
      }
    });
    return () => {
      cancelled = true;
      offState();
      offStream();
    };
  }, [engine]);

  useEffect(() => {
    if (view.alertSeq > lastAlert.current) {
      lastAlert.current = view.alertSeq;
      if (optionsRef.current.haptics) {
        Vibration.vibrate(ALERT_VIBRATION);
      }
    }
  }, [view.alertSeq]);

  // A failed start, pause, resume or stop is an alert too: it must not be visual only.
  useEffect(() => {
    if (error && optionsRef.current.haptics) {
      Vibration.vibrate(ALERT_VIBRATION);
    }
  }, [error]);

  const run = useCallback(async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'engine_error');
    } finally {
      setBusy(false);
    }
  }, []);

  return {
    view,
    busy,
    error,
    start: params =>
      run(async () => {
        if (isActivePhase(view.phase)) {
          return;
        }
        dispatch({ type: 'reset' });
        await engine.startCapture(params);
      }),
    pause: () => run(() => engine.pauseCapture()),
    resume: () => run(() => engine.resumeCapture()),
    stop: () => run(() => engine.stopCapture()),
    newConversation: () => run(() => engine.requestNewConversation()),
  };
}
