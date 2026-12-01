/**
 * Release configuration (Prompt 15): endpoints come only from the native build info and the app
 * fails closed (reserved .invalid endpoints) when anything is missing or unsafe.
 */

import {
  UNCONFIGURED,
  releaseConfig,
  releaseEndpointHost,
  type BuildInfo,
} from '../src/config';

const STAGING: BuildInfo = {
  environment: 'staging',
  apiBaseUrl: 'https://staging-api.example.org',
  streamUrl: 'wss://staging-api.example.org/v1/stream',
};

describe('releaseConfig', () => {
  it('uses the build environment and endpoints when they are valid', () => {
    expect(releaseConfig(STAGING)).toEqual({
      environment: 'staging',
      apiBaseUrl: 'https://staging-api.example.org',
      streamUrl: 'wss://staging-api.example.org/v1/stream',
      devTestBackendAuth: false,
    });
    expect(
      releaseConfig({
        ...STAGING,
        environment: 'production',
        apiBaseUrl: 'https://staging-api.example.org/',
      }).apiBaseUrl,
    ).toBe('https://staging-api.example.org');
  });

  it('fails closed without build info (module absent, for example iOS)', () => {
    expect(releaseConfig(null)).toBe(UNCONFIGURED);
    expect(releaseConfig(undefined)).toBe(UNCONFIGURED);
  });

  it.each([
    ['debug environment', { ...STAGING, environment: 'dev' }],
    ['empty environment', { ...STAGING, environment: '' }],
    [
      'cleartext API',
      { ...STAGING, apiBaseUrl: 'http://staging-api.example.org' },
    ],
    [
      'cleartext stream',
      { ...STAGING, streamUrl: 'ws://staging-api.example.org/v1/stream' },
    ],
    ['empty endpoints', { ...STAGING, apiBaseUrl: '', streamUrl: '' }],
    [
      'different hosts',
      { ...STAGING, streamUrl: 'wss://other.example.org/v1/stream' },
    ],
    [
      'query string',
      {
        ...STAGING,
        streamUrl: 'wss://staging-api.example.org/v1/stream?token=x',
      },
    ],
    [
      'credentials',
      { ...STAGING, apiBaseUrl: 'https://user:pw@staging-api.example.org' },
    ],
    [
      'emulator host',
      {
        ...STAGING,
        apiBaseUrl: 'https://10.0.2.2',
        streamUrl: 'wss://10.0.2.2/v1/stream',
      },
    ],
  ])('fails closed for %s', (_label, info) => {
    expect(releaseConfig(info)).toBe(UNCONFIGURED);
  });

  it('the fail-closed endpoints use the reserved .invalid domain over TLS', () => {
    expect(UNCONFIGURED.apiBaseUrl).toMatch(/^https:\/\/[^/]+\.invalid$/);
    expect(UNCONFIGURED.streamUrl).toMatch(/^wss:\/\/[^/]+\.invalid\//);
    expect(UNCONFIGURED.devTestBackendAuth).toBe(false);
  });
});

describe('releaseEndpointHost', () => {
  it('returns the host, ignoring the port', () => {
    expect(releaseEndpointHost('https://API.example.org:8443/x', 'https')).toBe(
      'api.example.org',
    );
  });

  it.each([
    'https://localhost',
    'https://127.0.0.1:8000',
    'https://[::1]',
    'https://',
    'https://host#fragment',
    'not a url',
  ])('rejects %s', value => {
    expect(releaseEndpointHost(value, 'https')).toBeNull();
  });
});
