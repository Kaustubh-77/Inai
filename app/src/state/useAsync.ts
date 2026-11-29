/** Small loader with explicit loading, offline, error and data states. */

import { useCallback, useEffect, useState } from 'react';

import { ApiError, OfflineError } from '../api/client';

export type AsyncState<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'offline' }
  | { status: 'unauthenticated' }
  | { status: 'error'; code: string };

export function useAsync<T>(
  load: () => Promise<T>,
  deps: ReadonlyArray<unknown>,
): [AsyncState<T>, () => void] {
  const [state, setState] = useState<AsyncState<T>>({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const stableLoad = useCallback(load, deps);

  useEffect(() => {
    let cancelled = false;
    setState({ status: 'loading' });
    stableLoad().then(
      data => !cancelled && setState({ status: 'ready', data }),
      (e: unknown) => {
        if (cancelled) {
          return;
        }
        if (e instanceof OfflineError) {
          setState({ status: 'offline' });
        } else if (e instanceof ApiError && e.status === 401) {
          setState({ status: 'unauthenticated' });
        } else {
          setState({
            status: 'error',
            code: e instanceof ApiError ? e.code : 'unknown',
          });
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [stableLoad, attempt]);

  return [state, () => setAttempt(a => a + 1)];
}
