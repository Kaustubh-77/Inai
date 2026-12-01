"""Connection and event limits for the ``/v1/stream`` WebSocket (Prompt 15, audit S9).

These bound the work a single client can cause in one server process:

- unauthenticated sockets waiting for ``stream.auth`` (process-wide);
- authenticated sockets per user, and new authenticated connections per user over time;
- control (text) messages and audio frames/bytes per connection, as token buckets.

Exceeding a limit closes the socket with ``rate_limited`` (4029). The native client treats that
as retryable with a slow backoff and records the outage as a capture gap, so a limit never hides
lost audio. The defaults are initial abuse bounds, well above normal use, and are configurable;
they must be tuned from measurement before production.

They are per process. With several server instances, and for per-IP limits on unauthenticated
traffic, the reverse proxy or load balancer must also enforce limits (see backend/README.md).
"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

Monotonic = Callable[[], float]


class TokenBucket:
    """Classic token bucket: ``capacity`` tokens, refilled at ``rate`` tokens per second."""

    def __init__(self, capacity: float, rate: float, now: float) -> None:
        if capacity <= 0 or rate <= 0:
            raise ValueError("capacity and rate must be positive")
        self.capacity = capacity
        self.rate = rate
        self._tokens = capacity
        self._updated = now

    def _refill(self, now: float) -> None:
        elapsed = max(0.0, now - self._updated)
        self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
        self._updated = now

    def available(self, now: float) -> float:
        self._refill(now)
        return self._tokens

    def take(self, amount: float, now: float) -> bool:
        """Takes ``amount`` tokens if available. A request larger than the capacity never fits."""
        self._refill(now)
        if amount > self._tokens:
            return False
        self._tokens -= amount
        return True

    def is_full(self, now: float) -> bool:
        self._refill(now)
        return self._tokens >= self.capacity


@dataclass(frozen=True)
class StreamLimitSettings:
    max_pending_auth: int = 100
    max_connections_per_user: int = 3
    # New authenticated connections per user: a burst of this many, refilled over a minute.
    user_connects_per_minute: int = 20
    text_burst: int = 50
    text_per_s: float = 10.0
    audio_frames_burst: int = 600
    audio_frames_per_s: float = 50.0
    audio_bytes_burst: int = 16 * 1024 * 1024
    audio_bytes_per_s: int = 512 * 1024


# Above this many tracked users, idle (full) connect buckets are dropped to bound memory.
_MAX_TRACKED_USERS = 10_000


class StreamLimiter:
    """Process-wide connection accounting. Used only from the event loop (no locking needed)."""

    def __init__(
        self, settings: StreamLimitSettings, monotonic: Monotonic = time.monotonic
    ) -> None:
        self.settings = settings
        self._now = monotonic
        self._pending = 0
        self._per_user: dict[uuid.UUID, int] = {}
        self._connects: dict[uuid.UUID, TokenBucket] = {}

    @property
    def pending(self) -> int:
        return self._pending

    def connections(self, user_id: uuid.UUID) -> int:
        return self._per_user.get(user_id, 0)

    def try_enter_pending(self) -> bool:
        if self._pending >= self.settings.max_pending_auth:
            return False
        self._pending += 1
        return True

    def leave_pending(self) -> None:
        self._pending = max(0, self._pending - 1)

    def try_enter_user(self, user_id: uuid.UUID) -> bool:
        """Admits an authenticated connection, or refuses it (too many open, or too frequent)."""
        if self._per_user.get(user_id, 0) >= self.settings.max_connections_per_user:
            return False
        now = self._now()
        bucket = self._connects.get(user_id)
        if bucket is None:
            self._prune(now)
            per_minute = self.settings.user_connects_per_minute
            bucket = TokenBucket(per_minute, per_minute / 60.0, now)
            self._connects[user_id] = bucket
        if not bucket.take(1, now):
            return False
        self._per_user[user_id] = self._per_user.get(user_id, 0) + 1
        return True

    def leave_user(self, user_id: uuid.UUID) -> None:
        count = self._per_user.get(user_id, 0) - 1
        if count > 0:
            self._per_user[user_id] = count
        else:
            self._per_user.pop(user_id, None)

    def _prune(self, now: float) -> None:
        if len(self._connects) < _MAX_TRACKED_USERS:
            return
        idle = [
            uid
            for uid, bucket in self._connects.items()
            if uid not in self._per_user and bucket.is_full(now)
        ]
        for uid in idle:
            del self._connects[uid]

    def connection_rates(self) -> "ConnectionRates":
        return ConnectionRates(self.settings, self._now)


class ConnectionRates:
    """Per-connection event budgets."""

    def __init__(self, settings: StreamLimitSettings, monotonic: Monotonic) -> None:
        now = monotonic()
        self._now = monotonic
        self._text = TokenBucket(settings.text_burst, settings.text_per_s, now)
        self._frames = TokenBucket(settings.audio_frames_burst, settings.audio_frames_per_s, now)
        self._bytes = TokenBucket(settings.audio_bytes_burst, settings.audio_bytes_per_s, now)

    def allow_text(self) -> bool:
        return self._text.take(1, self._now())

    def allow_audio(self, size: int) -> bool:
        now = self._now()
        # Both budgets must allow the frame; a refused frame consumes neither.
        if self._frames.available(now) < 1 or self._bytes.available(now) < size:
            return False
        self._frames.take(1, now)
        self._bytes.take(size, now)
        return True
