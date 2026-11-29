import {
  ApiClient,
  ApiError,
  OfflineError,
  groupHistory,
} from '../src/api/client';

function jsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  } as Response;
}

describe('ApiClient', () => {
  it('sends the token only in the Authorization header', async () => {
    const fetchImpl = jest
      .fn()
      .mockResolvedValue(
        jsonResponse(200, { languages: [], recording_available: false }),
      );
    const api = new ApiClient({
      baseUrl: 'https://api.test',
      getToken: async () => 'tok-123',
      fetchImpl,
    });
    await api.languages();
    const [url, init] = fetchImpl.mock.calls[0];
    expect(url).toBe('https://api.test/v1/languages');
    expect(url).not.toContain('tok-123');
    expect(init.headers.Authorization).toBe('Bearer tok-123');
  });

  it('fails without a request when signed out', async () => {
    const fetchImpl = jest.fn();
    const api = new ApiClient({
      baseUrl: 'https://api.test',
      getToken: async () => null,
      fetchImpl,
    });
    await expect(api.languages()).rejects.toMatchObject({ status: 401 });
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('maps problem details and network failures', async () => {
    const problem = jest
      .fn()
      .mockResolvedValue(
        jsonResponse(404, { code: 'not_found', title: 'Not found' }),
      );
    const api = new ApiClient({
      baseUrl: 'https://api.test',
      getToken: async () => 't',
      fetchImpl: problem,
    });
    await expect(api.conversation('x')).rejects.toEqual(
      new ApiError(404, 'not_found', 'Not found'),
    );
    const offline = new ApiClient({
      baseUrl: 'https://api.test',
      getToken: async () => 't',
      fetchImpl: jest
        .fn()
        .mockRejectedValue(new TypeError('Network request failed')),
    });
    await expect(offline.languages()).rejects.toBeInstanceOf(OfflineError);
  });

  it('sends an idempotency key on creates', async () => {
    const fetchImpl = jest
      .fn()
      .mockResolvedValue(jsonResponse(201, { id: 'c1' }));
    const api = new ApiClient({
      baseUrl: 'https://api.test',
      getToken: async () => 't',
      fetchImpl,
    });
    await api.createConversation({
      id: 'c1',
      local_date: '2026-11-26',
      timezone: 'Asia/Kolkata',
    });
    expect(fetchImpl.mock.calls[0][1].headers['Idempotency-Key']).toMatch(
      /^[0-9a-f-]{36}$/,
    );
  });
});

describe('groupHistory', () => {
  it('keeps day sessions and standalone conversations and drops malformed days', () => {
    const groups = groupHistory([
      {
        local_date: '2026-11-26',
        day_sessions: [{ id: 'd1', conversations: [] }],
        conversations: [{ id: 'c1' }],
      },
      { nope: true },
    ]);
    expect(groups).toHaveLength(1);
    expect(groups[0].day_sessions).toHaveLength(1);
    expect(groups[0].conversations).toHaveLength(1);
  });
});

describe('ApiClient day sessions', () => {
  it('opens a new day with an idempotency key', async () => {
    const fetchImpl = jest
      .fn()
      .mockResolvedValue(jsonResponse(201, { id: 'd-1', status: 'active' }));
    const api = new ApiClient({
      baseUrl: 'https://api.test',
      getToken: async () => 't',
      fetchImpl,
    });
    const day = {
      id: 'd-1',
      local_date: '2026-11-26',
      timezone: 'Asia/Kolkata',
    };
    await expect(api.openDay(day)).resolves.toEqual({
      dayId: 'd-1',
      resumed: false,
    });
    const [url, init] = fetchImpl.mock.calls[0];
    expect(url).toBe('https://api.test/v1/day-sessions');
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toEqual(day);
    expect(init.headers['Idempotency-Key']).toBeTruthy();
  });

  it('continues the open day on day_already_open and rethrows other errors', async () => {
    const open = jest.fn().mockResolvedValue(
      jsonResponse(409, {
        code: 'day_already_open',
        title: 'A day is already open',
        day_session_id: 'd-open',
      }),
    );
    const api = new ApiClient({
      baseUrl: 'https://api.test',
      getToken: async () => 't',
      fetchImpl: open,
    });
    const day = { id: 'd-2', local_date: '2026-11-26', timezone: 'UTC' };
    await expect(api.openDay(day)).resolves.toEqual({
      dayId: 'd-open',
      resumed: true,
    });
    const conflict = new ApiClient({
      baseUrl: 'https://api.test',
      getToken: async () => 't',
      fetchImpl: jest
        .fn()
        .mockResolvedValue(jsonResponse(409, { code: 'id_conflict' })),
    });
    await expect(conflict.openDay(day)).rejects.toBeInstanceOf(ApiError);
  });

  it('ends a day', async () => {
    const fetchImpl = jest
      .fn()
      .mockResolvedValue(jsonResponse(200, { id: 'd-1', status: 'completed' }));
    const api = new ApiClient({
      baseUrl: 'https://api.test',
      getToken: async () => 't',
      fetchImpl,
    });
    await api.endDay('d-1');
    expect(fetchImpl.mock.calls[0][0]).toBe(
      'https://api.test/v1/day-sessions/d-1/end',
    );
  });
});
