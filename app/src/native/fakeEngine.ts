/**
 * Scriptable in-memory engine for tests and UI development. It never captures or receives
 * audio; tests drive it by emitting status and stream events.
 */

import type {
  EngineConfig,
  EngineStatus,
  NativeAudioEngine,
  PermissionState,
  PlatformCapabilities,
  StartCaptureParams,
  StreamEvent,
  Unsubscribe,
} from './engineTypes';
import { IDLE_STATUS } from './engineTypes';

export class FakeAudioEngine implements NativeAudioEngine {
  readonly available = true;
  permission: PermissionState = 'granted';
  status: EngineStatus = IDLE_STATUS;
  config: EngineConfig | null = null;
  started: StartCaptureParams[] = [];
  calls: string[] = [];
  capabilities: PlatformCapabilities = {
    platform: 'android',
    osVersion: 'test',
    backgroundCapture: true,
    autoResumeAfterInterruption: false,
    requiresNotificationPermission: true,
    nativeTokenRefresh: false,
    haptics: true,
  };
  private stateListeners = new Set<(s: EngineStatus) => void>();
  private streamListeners = new Set<(e: StreamEvent) => void>();

  emitStatus(patch: Partial<EngineStatus>): void {
    this.status = { ...this.status, ...patch };
    this.stateListeners.forEach(l => l(this.status));
  }

  emitStream(event: StreamEvent): void {
    this.streamListeners.forEach(l => l(event));
  }

  requestPermission(): Promise<PermissionState> {
    this.calls.push('requestPermission');
    if (this.permission === 'undetermined') {
      this.permission = 'granted';
    }
    return Promise.resolve(this.permission);
  }
  getPermissionState(): Promise<PermissionState> {
    return Promise.resolve(this.permission);
  }
  getPlatformCapabilities(): Promise<PlatformCapabilities> {
    return Promise.resolve(this.capabilities);
  }
  configureEngine(config: EngineConfig): Promise<void> {
    this.config = config;
    return Promise.resolve();
  }
  getEngineStatus(): Promise<EngineStatus> {
    return Promise.resolve(this.status);
  }
  startCapture(params: StartCaptureParams): Promise<void> {
    this.started.push(params);
    this.emitStatus({
      captureState: 'capturing',
      connectivity: 'connected',
      streamId: params.streamId,
      conversationId: params.conversationId ?? null,
      mode: params.mode,
    });
    return Promise.resolve();
  }
  pauseCapture(): Promise<void> {
    this.calls.push('pause');
    this.emitStatus({ captureState: 'paused' });
    return Promise.resolve();
  }
  resumeCapture(): Promise<void> {
    this.calls.push('resume');
    this.emitStatus({ captureState: 'capturing', interruption: null });
    return Promise.resolve();
  }
  stopCapture(): Promise<void> {
    this.calls.push('stop');
    this.emitStatus({ captureState: 'stopped' });
    return Promise.resolve();
  }
  requestNewConversation(): Promise<void> {
    this.calls.push('newConversation');
    return Promise.resolve();
  }
  updateAuthToken(): Promise<void> {
    return Promise.resolve();
  }
  subscribeToStateChanges(
    listener: (status: EngineStatus) => void,
  ): Unsubscribe {
    this.stateListeners.add(listener);
    return () => this.stateListeners.delete(listener);
  }
  subscribeToStreamEvents(listener: (event: StreamEvent) => void): Unsubscribe {
    this.streamListeners.add(listener);
    return () => this.streamListeners.delete(listener);
  }
}
