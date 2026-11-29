import React from 'react';
import ReactTestRenderer, {
  act,
  type ReactTestInstance,
} from 'react-test-renderer';
import { Vibration } from 'react-native';

import App from '../App';
import { ApiClient } from '../src/api/client';
import { UnconfiguredAuthService } from '../src/auth/AuthService';
import { FakeAudioEngine } from '../src/native/fakeEngine';
import { RecordingScreen } from '../src/screens/RecordingScreen';
import {
  AppProvider,
  type Preferences,
  type Services,
} from '../src/state/AppContext';
import { ALERT_VIBRATION } from '../src/state/useRecording';

jest.mock(
  'react-native-safe-area-context',
  () => jest.requireActual('react-native-safe-area-context/jest/mock').default,
);

const LANGUAGES = {
  languages: [
    {
      code: 'en',
      display_name_native: 'English',
      display_name_en: 'English',
      status: 'verified_streaming',
      limitations: null,
    },
  ],
  recording_available: true,
  audio_formats: ['fake/any'],
};

function services(engine: FakeAudioEngine): Services {
  const fetchImpl = jest.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: () => Promise.resolve(LANGUAGES),
  });
  return {
    auth: new UnconfiguredAuthService(),
    api: new ApiClient({
      baseUrl: 'https://api.test',
      getToken: async () => 't',
      fetchImpl,
    }),
    engine,
    streamUrl: 'wss://api.test/v1/stream',
  };
}

const navigate = jest.fn();

async function renderRecording(
  engine: FakeAudioEngine,
  prefs: Partial<Preferences> = {},
) {
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  await act(async () => {
    renderer = ReactTestRenderer.create(
      <AppProvider
        services={services(engine)}
        initialPreferences={{ language: 'en', ...prefs }}
      >
        <RecordingScreen
          navigation={{ navigate } as never}
          route={{ key: 'r', name: 'Recording', params: { mode: 'specific' } }}
        />
      </AppProvider>,
    );
  });
  return renderer;
}

const byTestId = (root: ReactTestInstance, id: string) =>
  root.findAll(n => n.props.testID === id);

function press(root: ReactTestInstance, id: string) {
  const [node] = root.findAll(
    n => n.props.testID === id && typeof n.props.onPress === 'function',
  );
  return act(async () => {
    node.props.onPress();
  });
}

function texts(root: ReactTestInstance): string {
  return root
    .findAll(n => (n.type as unknown) === 'Text')
    .map(n => n.children.filter(c => typeof c === 'string').join(''))
    .join('|');
}

describe('App', () => {
  it('starts with onboarding', async () => {
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await act(async () => {
      renderer = ReactTestRenderer.create(<App />);
    });
    expect(byTestId(renderer.root, 'screen-onboarding').length).toBeGreaterThan(
      0,
    );
  });
});

describe('RecordingScreen', () => {
  beforeEach(() => jest.clearAllMocks());

  it('explains the microphone before asking for permission', async () => {
    const engine = new FakeAudioEngine();
    engine.permission = 'undetermined';
    const r = await renderRecording(engine);
    expect(texts(r.root)).toContain('Inai needs the microphone');
    expect(engine.calls).not.toContain('requestPermission');
    await press(r.root, 'permission-allow');
    expect(engine.calls).toContain('requestPermission');
  });

  it('starts only on explicit action, with the verified language and adapter format', async () => {
    const engine = new FakeAudioEngine();
    const r = await renderRecording(engine);
    expect(engine.started).toHaveLength(0);
    await press(r.root, 'recording-start');
    expect(engine.started).toHaveLength(1);
    expect(engine.started[0]).toMatchObject({
      mode: 'specific',
      language: 'en',
    });
    expect(engine.config).toEqual({
      streamUrl: 'wss://api.test/v1/stream',
      audioFormat: 'fake/any',
    });
    expect(byTestId(r.root, 'recording-status').length).toBeGreaterThan(0);
    expect(texts(r.root)).toContain('Recording');
  });

  it('does not start without a chosen verified language', async () => {
    const engine = new FakeAudioEngine();
    const r = await renderRecording(engine, { language: null });
    const [start] = r.root.findAll(
      n => n.props.testID === 'recording-start' && n.props.accessibilityState,
    );
    expect(start.props.accessibilityState.disabled).toBe(true);
  });

  it('hides partial captions from screen readers and shows finals and gaps', async () => {
    const engine = new FakeAudioEngine();
    const r = await renderRecording(engine);
    await press(r.root, 'recording-start');
    const streamId = engine.status.streamId ?? '';
    await act(async () => {
      engine.emitStream({
        type: 'transcript.partial',
        streamId,
        text: 'provisional words',
      });
    });
    const [partial] = r.root.findAll(
      n =>
        n.props.testID === 'partial-caption' &&
        n.props.importantForAccessibility,
    );
    expect(partial.props.importantForAccessibility).toBe('no-hide-descendants');
    expect(partial.props.accessibilityElementsHidden).toBe(true);
    expect(texts(r.root)).toContain('Live');

    await act(async () => {
      engine.emitStream({
        type: 'transcript.final',
        streamId,
        messageId: 'm1',
        conversationId: 'c1',
        text: 'confirmed words',
        startedAt: '2026-11-26T10:00:00Z',
        endedAt: '2026-11-26T10:00:01Z',
        timestampSource: 'chunk_bracketed',
      });
      engine.emitStream({
        type: 'gap.opened',
        streamId,
        clientGapId: 'g1',
        reason: 'network_loss',
        startedAt: '2026-11-26T10:00:02Z',
      });
    });
    expect(texts(r.root)).toContain('confirmed words');
    expect(texts(r.root)).not.toContain('provisional words');
    expect(byTestId(r.root, 'gap-marker').length).toBeGreaterThan(0);
  });

  it('signals an interruption with a banner and haptics, but not a user pause', async () => {
    const vibrate = jest
      .spyOn(Vibration, 'vibrate')
      .mockImplementation(() => undefined);
    const engine = new FakeAudioEngine();
    const r = await renderRecording(engine);
    await press(r.root, 'recording-start');
    await press(r.root, 'recording-pause');
    expect(texts(r.root)).toContain('Paused');
    expect(vibrate).not.toHaveBeenCalled();
    await press(r.root, 'recording-resume');
    await act(async () => {
      engine.emitStatus({
        captureState: 'interrupted',
        interruption: 'os_interruption',
        resumeRequiresUserAction: true,
      });
    });
    expect(byTestId(r.root, 'interruption-banner').length).toBeGreaterThan(0);
    expect(texts(r.root)).toContain('Tap Resume to continue recording.');
    expect(vibrate).toHaveBeenCalledWith(ALERT_VIBRATION);
    vibrate.mockRestore();
  });

  it('shows the active language and, after stopping, opens the saved transcript', async () => {
    const engine = new FakeAudioEngine();
    const r = await renderRecording(engine);
    await press(r.root, 'recording-start');
    expect(texts(r.root)).toContain('Captions in English (English)');
    const conversationId = engine.status.conversationId;
    await press(r.root, 'recording-stop');
    await press(r.root, 'recording-view-transcript');
    expect(navigate).toHaveBeenCalledWith('ConversationDetail', {
      conversationId,
    });
  });
  it('re-attaches to a capture that kept running while JS was away', async () => {
    const engine = new FakeAudioEngine();
    engine.status = {
      ...engine.status,
      captureState: 'capturing',
      connectivity: 'connected',
      streamId: 's-native',
    };
    const r = await renderRecording(engine);
    expect(byTestId(r.root, 'recording-stop').length).toBeGreaterThan(0);
    await press(r.root, 'recording-stop');
    expect(engine.calls).toContain('stop');
  });
});
