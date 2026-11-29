"""In-process stream runtimes.

A ``StreamRuntime`` owns the provider session of one stream and outlives any single socket, so a
reconnect inside the grace window reuses the live provider session and finals keep being
persisted while the device is disconnected (design.md section 8).

Limitation: runtimes are per server process. With several instances, a resume must reach the
instance that holds the runtime (sticky routing), otherwise a new provider session is opened. The
database state (checkpoints, CAS transitions) is correct across instances regardless.
"""

import asyncio
import collections
import contextlib
import datetime as dt
import uuid
from dataclasses import dataclass, field

from starlette.websockets import WebSocket

from inai_backend.asr.base import AsrSession
from inai_backend.streaming.protocol import CLOSE_MESSAGES, CloseCode, close_reason, server_message
from inai_backend.streaming.timeline import Anchor, ChunkIndex


@dataclass
class _Close:
    code: int
    payload: str | None


class Outbound:
    """Bounded outgoing queue for one socket. Partials are dropped when the queue is full
    (they are provisional and the next one supersedes them); everything else waits."""

    def __init__(self, websocket: WebSocket, maxsize: int) -> None:
        self._ws = websocket
        self._queue: asyncio.Queue[str | _Close] = asyncio.Queue(maxsize=maxsize)
        self.dropped_partials = 0
        self.closed = False
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        while True:
            item = await self._queue.get()
            if isinstance(item, _Close):
                with contextlib.suppress(Exception):
                    if item.payload is not None:
                        await self._ws.send_text(item.payload)
                    await self._ws.close(item.code)
                return
            try:
                await self._ws.send_text(item)
            except Exception:
                self.closed = True
                return

    def offer_partial(self, message: str) -> None:
        if self.closed:
            return
        try:
            self._queue.put_nowait(message)
        except asyncio.QueueFull:
            self.dropped_partials += 1

    async def send(self, message: str) -> None:
        if not self.closed:
            await self._queue.put(message)

    async def close(
        self, code: CloseCode | int, stream_id: uuid.UUID | None, **extra: object
    ) -> None:
        if self.closed:
            return
        self.closed = True
        payload = None
        if isinstance(code, CloseCode):
            payload = server_message(
                "stream.closed",
                stream_id,
                code=close_reason(code),
                message=CLOSE_MESSAGES[code],
                **extra,
            )
        await self._queue.put(_Close(int(code), payload))

    async def close_normal(self, stream_id: uuid.UUID, reason: str) -> None:
        if self.closed:
            return
        self.closed = True
        payload = server_message("stream.closed", stream_id, code=reason)
        await self._queue.put(_Close(1000, payload))

    async def wait_closed(self, timeout: float = 5.0) -> None:
        if self._task is not None:
            with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(self._task), timeout)


@dataclass
class ProviderSession:
    ordinal: int
    asr: AsrSession
    index: ChunkIndex = field(default_factory=ChunkIndex)
    task: asyncio.Task[None] | None = None
    # Rotation bookkeeping (T2.5): provider audio sent and when audio was last sent.
    audio_ms: int = 0
    last_sent_at: dt.datetime | None = None
    # After a forced rotation: finals ending at or before this time duplicate the overlap.
    overlap_until: dt.datetime | None = None


@dataclass
class StreamRuntime:
    user_id: uuid.UUID
    stream_id: uuid.UUID
    language: str | None
    provider_locale: str
    audio_format: str
    anchor: Anchor
    provider_session: ProviderSession | None = None
    outbound: Outbound | None = None
    last_audio_end: dt.datetime | None = None
    # Streams whose open gaps are closed by the first audio accepted on this attachment.
    close_gaps_on_first_audio: list[uuid.UUID] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Most recent chunks (seq, offset, duration, speech, payload), bounded by the provider's
    # rotation overlap. In memory only; replayed into a new session after a forced rotation.
    recent: collections.deque[tuple[int, int, int, bool, bytes]] = field(
        default_factory=collections.deque
    )
    recent_ms: int = 0

    def remember(self, chunk: tuple[int, int, int, bool, bytes], overlap_ms: int) -> None:
        if overlap_ms <= 0:
            return
        self.recent.append(chunk)
        self.recent_ms += chunk[2]
        while self.recent and self.recent_ms - self.recent[0][2] >= overlap_ms:
            self.recent_ms -= self.recent.popleft()[2]

    def forget_recent(self) -> None:
        self.recent.clear()
        self.recent_ms = 0

    async def stop_provider(self, *, flush: bool) -> None:
        """Finish (delivering pending finals) or abort the current provider session."""
        current = self.provider_session
        self.provider_session = None
        if current is None:
            return
        if flush:
            await current.asr.finish()
            if current.task is not None:
                with contextlib.suppress(asyncio.CancelledError):
                    await current.task
        else:
            await current.asr.abort()
            if current.task is not None:
                current.task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await current.task


class StreamRegistry:
    def __init__(self) -> None:
        self._runtimes: dict[tuple[uuid.UUID, uuid.UUID], StreamRuntime] = {}

    def get(self, user_id: uuid.UUID, stream_id: uuid.UUID) -> StreamRuntime | None:
        return self._runtimes.get((user_id, stream_id))

    def put(self, runtime: StreamRuntime) -> None:
        self._runtimes[(runtime.user_id, runtime.stream_id)] = runtime

    def pop(self, user_id: uuid.UUID, stream_id: uuid.UUID) -> StreamRuntime | None:
        return self._runtimes.pop((user_id, stream_id), None)

    def last_audio_ends(self) -> dict[uuid.UUID, dt.datetime]:
        return {
            rt.stream_id: rt.last_audio_end
            for rt in self._runtimes.values()
            if rt.last_audio_end is not None
        }

    async def discard(
        self, user_id: uuid.UUID, stream_id: uuid.UUID, close: CloseCode | None
    ) -> None:
        """Drop a runtime after expiry or remote end: abort its provider session (no new text is
        accepted for it) and close any attached socket."""
        runtime = self.pop(user_id, stream_id)
        if runtime is None:
            return
        await runtime.stop_provider(flush=False)
        if runtime.outbound is not None and close is not None:
            await runtime.outbound.close(close, stream_id)
        runtime.outbound = None

    async def shutdown(self) -> None:
        for key in list(self._runtimes):
            runtime = self._runtimes.pop(key)
            await runtime.stop_provider(flush=False)
