/**
 * Binds the typed `NativeAudioEngine` contract to the TurboModule, or to an explicit
 * "unavailable" engine when the module is not linked (for example in unit tests or a build
 * without the native engine). The unavailable engine never pretends to record.
 */

import { NativeEventEmitter, Platform } from 'react-native';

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
import { parseEngineStatus, parsePermission, parseStreamEvent } from './parse';
import NativeModule, { type Spec } from './specs/NativeInaiAudioEngine';

export const STATE_EVENT = 'InaiEngineState';
export const STREAM_EVENT = 'InaiStreamEvent';

export class EngineUnavailableError extends Error {
  constructor() {
    super('native_engine_unavailable');
    this.name = 'EngineUnavailableError';
  }
}

function parseCapabilities(raw: unknown): PlatformCapabilities {
  const value = (typeof raw === 'object' && raw !== null ? raw : {}) as Record<
    string,
    unknown
  >;
  const flag = (key: string): boolean => value[key] === true;
  return {
    platform: Platform.OS === 'ios' ? 'ios' : 'android',
    osVersion:
      typeof value.osVersion === 'string'
        ? value.osVersion
        : String(Platform.Version),
    // Every capability defaults to false: never advertise what the native side did not confirm.
    backgroundCapture: flag('backgroundCapture'),
    autoResumeAfterInterruption: flag('autoResumeAfterInterruption'),
    requiresNotificationPermission: flag('requiresNotificationPermission'),
    nativeTokenRefresh: flag('nativeTokenRefresh'),
    haptics: flag('haptics'),
  };
}

export class TurboAudioEngine implements NativeAudioEngine {
  readonly available = true;
  private readonly emitter: NativeEventEmitter;

  constructor(private readonly module: Spec) {
    this.emitter = new NativeEventEmitter(module);
  }

  async requestPermission(): Promise<PermissionState> {
    return parsePermission(await this.module.requestPermission());
  }

  async getPermissionState(): Promise<PermissionState> {
    return parsePermission(await this.module.getPermissionState());
  }

  async getPlatformCapabilities(): Promise<PlatformCapabilities> {
    return parseCapabilities(await this.module.getPlatformCapabilities());
  }

  configureEngine(config: EngineConfig): Promise<void> {
    if (!config.streamUrl.startsWith('wss://') && !__DEV__) {
      return Promise.reject(new Error('stream_url_must_use_tls'));
    }
    return this.module.configureEngine({ ...config });
  }

  async getEngineStatus(): Promise<EngineStatus> {
    return (
      parseEngineStatus(await this.module.getEngineStatus()) ?? IDLE_STATUS
    );
  }

  startCapture(params: StartCaptureParams): Promise<void> {
    return this.module.startCapture({ ...params });
  }

  pauseCapture(): Promise<void> {
    return this.module.pauseCapture();
  }

  resumeCapture(): Promise<void> {
    return this.module.resumeCapture();
  }

  stopCapture(): Promise<void> {
    return this.module.stopCapture();
  }

  requestNewConversation(): Promise<void> {
    return this.module.requestNewConversation();
  }

  updateAuthToken(token: string): Promise<void> {
    return this.module.updateAuthToken(token);
  }

  subscribeToStateChanges(
    listener: (status: EngineStatus) => void,
  ): Unsubscribe {
    const sub = this.emitter.addListener(STATE_EVENT, (raw: unknown) => {
      const status = parseEngineStatus(raw);
      if (status) {
        listener(status);
      }
    });
    return () => sub.remove();
  }

  subscribeToStreamEvents(listener: (event: StreamEvent) => void): Unsubscribe {
    const sub = this.emitter.addListener(STREAM_EVENT, (raw: unknown) => {
      const event = parseStreamEvent(raw);
      if (event) {
        listener(event);
      }
    });
    return () => sub.remove();
  }
}

export class UnavailableAudioEngine implements NativeAudioEngine {
  readonly available = false;
  requestPermission(): Promise<PermissionState> {
    return Promise.resolve('denied');
  }
  getPermissionState(): Promise<PermissionState> {
    return Promise.resolve('denied');
  }
  getPlatformCapabilities(): Promise<PlatformCapabilities> {
    return Promise.resolve(parseCapabilities({}));
  }
  configureEngine(): Promise<void> {
    return Promise.reject(new EngineUnavailableError());
  }
  getEngineStatus(): Promise<EngineStatus> {
    return Promise.resolve(IDLE_STATUS);
  }
  startCapture(): Promise<void> {
    return Promise.reject(new EngineUnavailableError());
  }
  pauseCapture(): Promise<void> {
    return Promise.reject(new EngineUnavailableError());
  }
  resumeCapture(): Promise<void> {
    return Promise.reject(new EngineUnavailableError());
  }
  stopCapture(): Promise<void> {
    return Promise.resolve();
  }
  requestNewConversation(): Promise<void> {
    return Promise.reject(new EngineUnavailableError());
  }
  updateAuthToken(): Promise<void> {
    return Promise.resolve();
  }
  subscribeToStateChanges(): Unsubscribe {
    return () => undefined;
  }
  subscribeToStreamEvents(): Unsubscribe {
    return () => undefined;
  }
}

export function createAudioEngine(): NativeAudioEngine {
  return NativeModule
    ? new TurboAudioEngine(NativeModule)
    : new UnavailableAudioEngine();
}
