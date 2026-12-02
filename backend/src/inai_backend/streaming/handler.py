"""WebSocket endpoint ``/v1/stream`` (T2.1) and stream orchestration.

Flow: accept, require ``stream.auth`` as the first message within the configured timeout, verify
the Firebase ID token, provision the user, then ``stream.start`` (new or resume). Audio arrives as
binary frames, is accepted strictly in sequence, acknowledged, handed to the provider session and
then dropped. Finals are persisted by the server and sent as ``transcript.final`` with the
persisted message ID; partials are forwarded and never stored.

Logging records event types and reason codes only: never tokens, audio or transcript text.
"""

import asyncio
import contextlib
import datetime as dt
import logging
import uuid
from collections.abc import Callable
from typing import Any, NoReturn, TypeVar

import anyio
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocket, WebSocketDisconnect

from inai_backend import consents
from inai_backend.api.deps import Services
from inai_backend.asr.base import AsrError, AsrProvider, AudioChunk, ResultKind
from inai_backend.auth.users import AccountDeleted, provision_user
from inai_backend.auth.verifier import InvalidToken, VerifiedPrincipal, VerifierUnavailable
from inai_backend.streaming import gaps, service
from inai_backend.streaming.protocol import (
    CaptureGapReport,
    CloseCode,
    ProtocolError,
    SegmentNew,
    SegmentSuggested,
    StreamAuth,
    StreamEnd,
    StreamPause,
    StreamReauth,
    StreamResume,
    StreamStart,
    parse_chunk_frame,
    parse_client_text,
    server_message,
)
from inai_backend.streaming.registry import Outbound, ProviderSession, StreamRuntime
from inai_backend.streaming.rotation import Rotation, RotationLimits, decide
from inai_backend.streaming.timeline import Anchor, map_final

log = logging.getLogger(__name__)
T = TypeVar("T")


class _Closed(Exception):
    """The connection has been closed by us; stop the receive loop."""


class StreamConnection:
    def __init__(self, websocket: WebSocket, services: Services, provider: AsrProvider) -> None:
        self.ws = websocket
        self.s = services
        self.provider = provider
        self.out = Outbound(websocket, services.settings.outbound_queue_size)
        self.user_id: uuid.UUID | None = None
        self.subject: str | None = None
        self.token_expires_at: dt.datetime | None = None
        self.runtime: StreamRuntime | None = None
        self.ended = False
        self.rates = services.limits.connection_rates()
        self._pending_slot = False
        self._user_slot: uuid.UUID | None = None

    # --- helpers --------------------------------------------------------------------------

    async def db(self, fn: Callable[[Session], T]) -> T:
        return await run_in_threadpool(self.s.db.run, fn)

    def now(self) -> dt.datetime:
        return self.s.clock.now()

    @property
    def stream_id(self) -> uuid.UUID | None:
        return self.runtime.stream_id if self.runtime else None

    async def close(self, code: CloseCode, **extra: object) -> NoReturn:
        log.info("stream_close code=%s", code.name)
        await self.out.close(code, self.stream_id, **extra)
        raise _Closed

    async def _verify(self, token: str) -> VerifiedPrincipal:
        # Long-lived session: also check Firebase revocation (disabled/deleted/revoked users).
        try:
            return await run_in_threadpool(
                lambda: self.s.verifier.verify(token, check_revoked=True)
            )
        except InvalidToken:
            await self.close(CloseCode.AUTH_FAILED)
        except VerifierUnavailable:
            # Not a verdict on the token: the client retries with backoff.
            await self.close(CloseCode.SERVER_ERROR)

    # --- receive loop ---------------------------------------------------------------------

    async def run(self) -> None:
        await self.ws.accept()
        self.out.start()
        limits = self.s.limits
        try:
            if not limits.try_enter_pending():
                log.warning("stream_rate_limited kind=pending_auth")
                await self.close(CloseCode.RATE_LIMITED)
            self._pending_slot = True
            await self._authenticate()
            limits.leave_pending()
            self._pending_slot = False
            while True:
                message = await self._receive()
                if message.get("bytes") is not None:
                    if not self.rates.allow_audio(len(message["bytes"])):
                        await self._rate_limited("audio")
                    await self._on_audio(message["bytes"])
                elif message.get("text") is not None:
                    if not self.rates.allow_text():
                        await self._rate_limited("text")
                    await self._on_text(message["text"])
        except _Closed:
            pass
        except WebSocketDisconnect:
            log.info("stream_socket_disconnected")
        except ProtocolError as exc:
            log.info("stream_protocol_error detail=%s", exc.detail.split(":")[0])
            with contextlib.suppress(_Closed):
                await self.close(exc.code, detail=exc.detail)
        except Exception as exc:
            log.error("stream_handler_error type=%s", type(exc).__name__)
            with contextlib.suppress(_Closed):
                await self.close(CloseCode.SERVER_ERROR)
        finally:
            if self._pending_slot:
                limits.leave_pending()
                self._pending_slot = False
            if self._user_slot is not None:
                limits.leave_user(self._user_slot)
                self._user_slot = None
            await self._detach()
            await self.out.wait_closed()

    async def _rate_limited(self, kind: str) -> NoReturn:
        # Kind only: no identifiers, tokens or content in logs.
        log.warning("stream_rate_limited kind=%s", kind)
        await self.close(CloseCode.RATE_LIMITED)

    async def _receive(self) -> dict[str, Any]:
        timeout = None
        if self.token_expires_at is not None:
            timeout = (self.token_expires_at - self.now()).total_seconds()
            if timeout <= 0:
                await self.close(CloseCode.AUTH_EXPIRED)
        try:
            message: dict[str, Any] = dict(await asyncio.wait_for(self.ws.receive(), timeout))
        except TimeoutError:
            await self.close(CloseCode.AUTH_EXPIRED)
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code", 1000))
        return message

    async def _authenticate(self) -> None:
        try:
            first: dict[str, Any] = dict(
                await asyncio.wait_for(self.ws.receive(), self.s.settings.ws_auth_timeout_s)
            )
        except TimeoutError:
            await self.close(CloseCode.AUTH_TIMEOUT)
        if first["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(first.get("code", 1000))
        raw = first.get("text")
        if raw is None:
            await self.close(CloseCode.AUTH_FAILED)
        msg = parse_client_text(raw)
        if not isinstance(msg, StreamAuth):
            await self.close(CloseCode.AUTH_FAILED)
        assert isinstance(msg, StreamAuth)
        principal = await self._verify(msg.token)
        try:
            user = await self.db(lambda s: provision_user(s, principal.subject))
        except AccountDeleted:
            await self.close(CloseCode.AUTH_FAILED)
        if not self.s.limits.try_enter_user(user.id):
            log.warning("stream_rate_limited kind=user_connections")
            await self.close(CloseCode.RATE_LIMITED)
        self._user_slot = user.id
        self.user_id, self.subject = user.id, principal.subject
        self.token_expires_at = principal.expires_at
        await self.out.send(
            server_message("stream.auth.ok", None, expires_at=principal.expires_at.isoformat())
        )

    async def _on_text(self, raw: str) -> None:
        msg = parse_client_text(raw)
        if isinstance(msg, StreamReauth):
            principal = await self._verify(msg.token)
            if principal.subject != self.subject:
                await self.close(CloseCode.AUTH_FAILED)
            self.token_expires_at = principal.expires_at
            await self.out.send(
                server_message(
                    "stream.auth.ok", self.stream_id, expires_at=principal.expires_at.isoformat()
                )
            )
        elif isinstance(msg, StreamAuth):
            raise ProtocolError(CloseCode.PROTOCOL_ERROR, "already_authenticated")
        elif isinstance(msg, StreamStart):
            await self._on_start(msg)
        else:
            if self.runtime is None or msg.stream_id != self.runtime.stream_id:
                raise ProtocolError(CloseCode.PROTOCOL_ERROR, "no_such_stream_on_connection")
            if isinstance(msg, StreamPause):
                await self._on_pause(msg.event_id)
            elif isinstance(msg, StreamResume):
                await self._on_resume_paused(msg.event_id)
            elif isinstance(msg, StreamEnd):
                await self._on_end()
            elif isinstance(msg, CaptureGapReport):
                await self._on_gap(msg)
            elif isinstance(msg, SegmentSuggested | SegmentNew):
                await self._on_segment(msg)

    # --- start / resume -------------------------------------------------------------------

    async def _expire_due_for_user(self) -> None:
        assert self.user_id is not None
        user_id = self.user_id
        grace = self.s.settings.reconnect_grace_s
        ends = self.s.registry.last_audio_ends()
        now = self.now()
        expired = await self.db(lambda s: service.expire_due(s, now, grace, ends, user_id=user_id))
        for uid, sid in expired:
            await self.s.registry.discard(uid, sid, CloseCode.STREAM_EXPIRED)

    async def _reject(self, exc: service.StreamRejected) -> None:
        extra: dict[str, object] = dict(exc.extra)
        if exc.code is CloseCode.STREAM_ALREADY_ACTIVE:
            assert self.user_id is not None
            user_id = self.user_id
            # Recovery details go to the account owner only (this socket is authenticated as them).
            info = await self.db(lambda s: service.active_stream(s, user_id))
            if info is not None:
                extra["active_stream"] = info
        await self.close(exc.code, **extra)

    async def _on_start(self, msg: StreamStart) -> None:
        if self.runtime is not None:
            raise ProtocolError(CloseCode.PROTOCOL_ERROR, "stream_already_started_on_connection")
        await self._expire_due_for_user()
        if msg.resume:
            await self._resume(msg)
        else:
            await self._start_new(msg)

    async def _start_new(self, msg: StreamStart) -> None:
        assert self.user_id is not None
        if msg.language is None or msg.audio_format is None or msg.anchor_utc_ms is None:
            raise ProtocolError(CloseCode.PROTOCOL_ERROR, "missing_start_fields")
        # A new recording needs acknowledgement of the current notices. Resuming an existing
        # stream does not, so a notice update never cuts off a recording in progress.
        required = self.s.settings.required_notices
        start_user = self.user_id
        if required and not await self.db(lambda s: consents.is_complete(s, start_user, required)):
            await self.close(CloseCode.CONSENT_REQUIRED)
        entry = self.s.catalog.find_verified(msg.language)
        if entry is None:
            await self.close(CloseCode.LANGUAGE_UNAVAILABLE)
        assert entry is not None
        if msg.audio_format not in self.provider.capabilities.audio_formats:
            raise ProtocolError(CloseCode.PROTOCOL_ERROR, "unsupported_audio_format")
        if msg.continues_stream_id is None:
            if msg.mode == "full_day_hybrid" and (
                msg.day_session_id is None or msg.conversation is not None
            ):
                raise ProtocolError(CloseCode.PROTOCOL_ERROR, "full_day_needs_day_session_only")
            if msg.mode == "specific" and msg.day_session_id is not None:
                raise ProtocolError(CloseCode.PROTOCOL_ERROR, "specific_has_no_day_session")
        now = self.now()
        anchor = Anchor.from_client(msg.anchor_utc_ms, now, self.s.settings.clock_skew_threshold_ms)
        user_id = self.user_id
        try:
            state = await self.db(
                lambda s: service.start_stream(
                    s,
                    user_id,
                    stream_id=msg.stream_id,
                    conversation=msg.conversation,
                    continues_stream_id=msg.continues_stream_id,
                    language=entry.app_code,
                    provider_id=entry.provider_id,
                    provider_locale=entry.provider_locale,
                    anchor_utc=anchor.utc,
                    clock_skew_ms=anchor.clock_skew_ms,
                    now=now,
                    mode=msg.mode,
                    day_session_id=msg.day_session_id,
                )
            )
        except service.StreamRejected as exc:
            await self._reject(exc)
            return
        runtime = StreamRuntime(
            user_id=user_id,
            stream_id=state.stream_id,
            language=entry.app_code,
            provider_locale=entry.provider_locale,
            audio_format=msg.audio_format,
            anchor=anchor,
        )
        if msg.continues_stream_id is not None:
            runtime.close_gaps_on_first_audio.append(msg.continues_stream_id)
        await self._attach(runtime, state)

    async def _resume(self, msg: StreamStart) -> None:
        assert self.user_id is not None
        user_id = self.user_id
        grace = self.s.settings.reconnect_grace_s
        now = self.now()
        existing = self.s.registry.get(user_id, msg.stream_id)
        last_end = existing.last_audio_end if existing else None
        try:
            state = await self.db(
                lambda s: service.resume_stream(s, user_id, msg.stream_id, now, grace, last_end)
            )
        except service.StreamRejected as exc:
            await self._reject(exc)
            return
        if state.status in ("expired", "ended"):
            await self.s.registry.discard(user_id, msg.stream_id, None)
            await self.close(
                CloseCode.STREAM_EXPIRED if state.status == "expired" else CloseCode.STREAM_ENDED
            )
        runtime = existing
        if runtime is None:
            # No live runtime in this process (for example after a server restart): rebuild from
            # the checkpoint. A new provider session will be opened on the next speech chunk.
            fmt = msg.audio_format
            if fmt is None or fmt not in self.provider.capabilities.audio_formats:
                raise ProtocolError(CloseCode.PROTOCOL_ERROR, "audio_format_required_for_resume")
            if state.anchor_utc is None or state.provider_locale is None:
                await self.close(CloseCode.STREAM_NOT_FOUND)
            assert state.anchor_utc is not None and state.provider_locale is not None
            runtime = StreamRuntime(
                user_id=user_id,
                stream_id=state.stream_id,
                language=state.language,
                provider_locale=state.provider_locale,
                audio_format=fmt,
                anchor=Anchor(utc=state.anchor_utc, clock_skew_ms=state.clock_skew_ms or 0),
            )
        elif runtime.outbound is not None and runtime.outbound is not self.out:
            # A half-open older socket for the same stream: replace the transport, same stream.
            await runtime.outbound.close(CloseCode.TRANSPORT_REPLACED, runtime.stream_id)
        runtime.close_gaps_on_first_audio.append(state.stream_id)
        await self._attach(runtime, state)

    async def _attach(self, runtime: StreamRuntime, state: service.StreamState) -> None:
        runtime.outbound = self.out
        self.runtime = runtime
        self.s.registry.put(runtime)
        await self.out.send(
            server_message(
                "audio.ack",
                runtime.stream_id,
                last_accepted_sequence=state.last_accepted_sequence,
                stream_status=state.status,
                conversation_id=str(state.conversation_id) if state.conversation_id else None,
                day_session_id=str(state.day_session_id) if state.day_session_id else None,
            )
        )

    async def _detach(self) -> None:
        runtime = self.runtime
        if runtime is None or self.ended or runtime.outbound is not self.out:
            return
        runtime.outbound = None
        user_id, stream_id = runtime.user_id, runtime.stream_id
        now = self.now()
        grace = self.s.settings.reconnect_grace_s
        # Shielded: if this connection's task is cancelled (server shutdown, client teardown),
        # the disconnect must still be recorded, or the stream would hold the user's slot as
        # "active" with no socket and never enter the grace window. Starlette cancels through
        # anyio cancel scopes, so an anyio shield is needed (asyncio.shield is not enough).
        with anyio.CancelScope(shield=True), contextlib.suppress(Exception):
            await self.db(lambda s: service.mark_disconnected(s, user_id, stream_id, now, grace))

    # --- audio ----------------------------------------------------------------------------

    async def _on_audio(self, frame: bytes) -> None:
        runtime = self.runtime
        if runtime is None:
            raise ProtocolError(CloseCode.PROTOCOL_ERROR, "audio_before_start")
        header, payload = parse_chunk_frame(frame, self.s.settings.max_chunk_bytes)
        if header.stream_id != runtime.stream_id:
            raise ProtocolError(CloseCode.PROTOCOL_ERROR, "wrong_stream")
        user_id, stream_id, seq = runtime.user_id, runtime.stream_id, header.seq
        async with runtime.lock:
            outcome, last = await self.db(
                lambda s: service.accept_chunk(s, user_id, stream_id, seq)
            )
            if outcome is service.ChunkOutcome.ACCEPTED:
                start_at = runtime.anchor.at(header.capture_offset_ms)
                runtime.last_audio_end = runtime.anchor.at(
                    header.capture_offset_ms + header.duration_ms
                )
                if runtime.close_gaps_on_first_audio:
                    streams = list(runtime.close_gaps_on_first_audio)
                    runtime.close_gaps_on_first_audio.clear()
                    await self.db(
                        lambda s: [
                            gaps.close_open_gaps(s, user_id, sid, start_at) for sid in streams
                        ]
                    )
                await self._to_provider(
                    runtime,
                    header.seq,
                    header.capture_offset_ms,
                    header.duration_ms,
                    header.vad_speech,
                    payload,
                )
            del payload  # beyond the hand-off, audio is kept only in the bounded pre-roll
        if outcome in (service.ChunkOutcome.ACCEPTED, service.ChunkOutcome.DUPLICATE):
            await self.out.send(server_message("audio.ack", stream_id, last_accepted_sequence=last))
        elif outcome is service.ChunkOutcome.OUT_OF_ORDER:
            await self.out.send(
                server_message(
                    "stream.warning",
                    stream_id,
                    code="sequence_not_contiguous",
                    expected_seq=last + 1,
                )
            )
        else:
            await self.out.send(
                server_message("stream.warning", stream_id, code="stream_not_active")
            )

    async def _to_provider(
        self,
        runtime: StreamRuntime,
        seq: int,
        offset: int,
        duration: int,
        speech: bool,
        payload: bytes,
        retried: bool = False,
    ) -> None:
        current = runtime.provider_session
        caps = self.provider.capabilities
        limits = RotationLimits(
            max_session_ms=int(caps.max_session_duration_s * 1000)
            if caps.max_session_duration_s
            else None,
            idle_timeout_ms=int(caps.idle_timeout_s * 1000) if caps.idle_timeout_s else None,
            margin_ms=int(self.s.settings.rotation_margin_s * 1000),
            overlap_ms=caps.rotation_overlap_ms,
        )
        now = self.now()
        replay: list[tuple[int, int, int, bool, bytes]] = []
        if current is not None:
            idle_ms = (
                (now - current.last_sent_at).total_seconds() * 1000 if current.last_sent_at else 0.0
            )
            action = decide(
                limits,
                session_audio_ms=current.audio_ms,
                idle_ms=idle_ms,
                chunk_ms=duration,
                speech=speech,
            )
            if action is not Rotation.NONE:
                log.info("provider_rotation reason=%s", action.value)
                if action is Rotation.FORCED:
                    replay = list(runtime.recent)
                await runtime.stop_provider(flush=True)
                runtime.forget_recent()
                current = None
                if action is Rotation.PLANNED:
                    return  # rotate at silence: the next speech chunk opens a new session
        runtime.remember((seq, offset, duration, speech, payload), limits.overlap_ms)
        if current is None:
            if not speech and not replay:
                # A provider session opens on the first speech chunk. Keep the last
                # PREROLL_MS of audio before it (bounded, in memory) so the start of the first
                # word, which precedes the device's speech detection, reaches the recogniser.
                runtime.preroll.add((seq, offset, duration, speech, payload))
                return
            user_id, stream_id = runtime.user_id, runtime.stream_id
            try:
                asr = await self.provider.open_session(
                    runtime.provider_locale, runtime.audio_format
                )
            except AsrError as exc:
                log.warning("asr_open_failed code=%s", exc.code)
                runtime.preroll.clear()  # this chunk is not sent: the lead-in no longer leads in
                await self.out.send(
                    server_message("stream.warning", stream_id, code="provider_unavailable")
                )
                return
            # After a forced rotation the overlap replay is the lead-in; otherwise the buffered
            # pre-roll, only if it ends exactly where this chunk starts.
            lead = [] if replay else runtime.preroll.take(seq, offset)
            runtime.preroll.clear()
            ordinal = await self.db(lambda s: service.open_provider_session(s, user_id, stream_id))
            current = ProviderSession(ordinal=ordinal, asr=asr)
            if replay:
                # Finals of this session that end within the replayed audio duplicate the
                # previous session's results for the same speech.
                current.overlap_until = runtime.anchor.at(offset)
            runtime.provider_session = current
            current.task = asyncio.create_task(_consume(self.s, runtime, current))
            for r_seq, r_offset, r_duration, r_speech, r_payload in replay:
                await self._send_to_session(
                    current, r_seq, r_offset, r_duration, r_speech, r_payload
                )
            for l_seq, l_offset, l_duration, l_speech, l_payload in lead:
                await self._send_to_session(
                    current, l_seq, l_offset, l_duration, l_speech, l_payload
                )
            del lead
        sent = await self._send_to_session(current, seq, offset, duration, speech, payload)
        if not sent and runtime.provider_session is current and not retried:
            # The provider closed the session on its own (for example inactivity) before the
            # consumer noticed: open a fresh one once and resend this chunk.
            runtime.provider_session = None
            await self._to_provider(runtime, seq, offset, duration, speech, payload, retried=True)

    async def _send_to_session(
        self,
        current: ProviderSession,
        seq: int,
        offset: int,
        duration: int,
        speech: bool,
        payload: bytes,
    ) -> bool:
        """Returns False if the session was already closed (the chunk did not reach it)."""
        current.index.add(seq, offset, duration)
        current.audio_ms += duration
        current.last_sent_at = self.now()
        try:
            await current.asr.send_audio(AudioChunk(seq, offset, duration, speech, payload))
        except AsrError as exc:
            log.warning("asr_send_failed code=%s", exc.code)
            return exc.code not in ("session_closed", "disconnected")
        return True

    # --- controls -------------------------------------------------------------------------

    async def _on_pause(self, event_id: uuid.UUID) -> None:
        runtime = self.runtime
        assert runtime is not None
        user_id, stream_id, now = runtime.user_id, runtime.stream_id, self.now()
        async with runtime.lock:
            paused = await self.db(lambda s: service.pause_stream(s, user_id, stream_id, now))
            if paused:
                # User pause is not a gap. Flush pending finals and release the provider session.
                await runtime.stop_provider(flush=True)
        await self.out.send(
            server_message(
                "audio.ack",
                stream_id,
                in_reply_to=str(event_id),
                stream_status="paused" if paused else "unchanged",
            )
        )

    async def _on_resume_paused(self, event_id: uuid.UUID) -> None:
        runtime = self.runtime
        assert runtime is not None
        user_id, stream_id, now = runtime.user_id, runtime.stream_id, self.now()
        resumed = await self.db(lambda s: service.resume_paused(s, user_id, stream_id, now))
        await self.out.send(
            server_message(
                "audio.ack",
                stream_id,
                in_reply_to=str(event_id),
                stream_status="active" if resumed else "unchanged",
            )
        )

    async def _on_end(self) -> None:
        runtime = self.runtime
        assert runtime is not None
        user_id, stream_id, now = runtime.user_id, runtime.stream_id, self.now()
        async with runtime.lock:
            await runtime.stop_provider(flush=True)  # persist every pending final first
            await self.db(
                lambda s: service.end_stream(
                    s,
                    user_id,
                    stream_id,
                    now,
                    reason="user_stop",
                    from_statuses=("active", "paused"),
                )
            )
        self.ended = True
        self.s.registry.pop(user_id, stream_id)
        runtime.outbound = None
        await self.out.close_normal(stream_id, "stream_ended")
        raise _Closed

    async def _on_segment(self, msg: "SegmentSuggested | SegmentNew") -> None:
        runtime = self.runtime
        assert runtime is not None
        user_id, stream_id, now = runtime.user_id, runtime.stream_id, self.now()
        source = "manual_segment" if isinstance(msg, SegmentNew) else "auto_segment"
        at = runtime.anchor.at(msg.at_offset_ms)
        outcome = await self.db(
            lambda s: service.apply_boundary(
                s,
                user_id,
                stream_id,
                source=source,
                at=at,
                client_event_id=msg.event_id,
                now=now,
            )
        )
        await self.out.send(
            server_message(
                "audio.ack", stream_id, in_reply_to=str(msg.event_id), segment=outcome.value
            )
        )

    async def _on_gap(self, msg: CaptureGapReport) -> None:
        runtime = self.runtime
        assert runtime is not None
        user_id, stream_id = runtime.user_id, runtime.stream_id
        start = runtime.anchor.at(msg.start_offset_ms)
        end = runtime.anchor.at(msg.end_offset_ms) if msg.end_offset_ms is not None else None
        if end is not None and end <= start:
            raise ProtocolError(CloseCode.PROTOCOL_ERROR, "gap_end_before_start")
        runtime.preroll.clear()  # audio was lost: buffered lead-in must not cross the gap
        try:
            await self.db(
                lambda s: gaps.report_client_gap(
                    s, user_id, stream_id, msg.client_gap_id, msg.reason, start, end
                )
            )
        except gaps.StreamNotFound:
            await self.close(CloseCode.STREAM_NOT_FOUND)
        await self.out.send(server_message("audio.ack", stream_id, in_reply_to=str(msg.event_id)))


async def _consume(services: Services, runtime: StreamRuntime, current: ProviderSession) -> None:
    """Read one provider session's results: forward partials, persist and forward finals."""
    user_id, stream_id = runtime.user_id, runtime.stream_id
    limit = services.settings.max_segment_s
    max_segment = dt.timedelta(seconds=limit) if limit else None
    try:
        async for result in current.asr.results():
            if result.kind is ResultKind.PARTIAL:
                if runtime.outbound is not None:
                    runtime.outbound.offer_partial(
                        server_message(
                            "transcript.partial", stream_id, text=result.text, provisional=True
                        )
                    )
                continue
            if not result.text.strip():
                continue
            timing = map_final(
                current.index, runtime.anchor, result.start_ms, result.end_ms, services.clock.now()
            )
            if current.overlap_until is not None and timing.ended_at <= current.overlap_until:
                # Re-recognised overlap after a forced rotation: already transcribed.
                log.info("rotation_overlap_final_dropped")
                continue
            key = f"{current.ordinal}:{result.result_ordinal}"
            persisted = await run_in_threadpool(
                services.db.run,
                lambda s, r=result, t=timing, k=key: service.persist_final(
                    s,
                    user_id,
                    stream_id,
                    source_event_key=k,
                    original_text=r.text,
                    timing=t,
                    language=runtime.language,
                    provider_locale=r.provider_locale or runtime.provider_locale,
                    confidence=r.confidence,
                    max_segment=max_segment,
                ),
            )
            if persisted is None:
                log.warning("final_dropped_no_routing_target")
                continue
            if runtime.outbound is not None and persisted.opened_source is not None:
                await runtime.outbound.send(
                    server_message(
                        "segment.opened",
                        stream_id,
                        conversation_id=str(persisted.conversation_id),
                        source=persisted.opened_source,
                    )
                )
            if runtime.outbound is not None:
                await runtime.outbound.send(
                    server_message(
                        "transcript.final",
                        stream_id,
                        message_id=str(persisted.message_id),
                        conversation_id=str(persisted.conversation_id),
                        text=result.text,
                        started_at=timing.started_at.isoformat(),
                        ended_at=timing.ended_at.isoformat(),
                        timestamp_source=timing.source.value,
                    )
                )
    except AsrError as exc:
        log.warning("asr_session_failed code=%s", exc.code)
        await _provider_failed(services, runtime, current)
        return
    except Exception as exc:
        # A bug or database failure while persisting must not silently stop transcription:
        # drop this provider session, record the unfinalised audio as a gap (never invent text)
        # and let the next speech open a fresh session.
        # Type only: a database error message would include statement parameters (transcript text).
        log.error("final_processing_failed type=%s", type(exc).__name__)
        with contextlib.suppress(Exception):
            await current.asr.abort()
        await _provider_failed(services, runtime, current)
        return
    # The provider ended the session itself (for example an inactivity close). It is not a
    # failure: forget it so the next speech chunk opens a fresh session instead of being sent
    # to a closed one.
    if runtime.provider_session is current:
        runtime.provider_session = None


async def _provider_failed(
    services: Services, runtime: StreamRuntime, current: ProviderSession
) -> None:
    """Record a server-detected gap for accepted audio that has no final result (never invent
    text), and let the next speech chunk open a new provider session."""
    if runtime.provider_session is current:
        runtime.provider_session = None
    bracket = current.index.bracket()
    user_id, stream_id = runtime.user_id, runtime.stream_id
    if bracket is not None:
        start = runtime.anchor.at(bracket[0])
        end = runtime.anchor.at(bracket[1])
        key = f"provider_failure:{current.ordinal}"
        await run_in_threadpool(
            services.db.run,
            lambda s: gaps.record_server_gap(
                s, user_id, stream_id, key, "provider_error", start, end
            ),
        )
    if runtime.outbound is not None:
        await runtime.outbound.send(
            server_message("stream.warning", stream_id, code="provider_error")
        )


async def stream_endpoint(websocket: WebSocket) -> None:
    services: Services = websocket.app.state.services
    provider: AsrProvider = websocket.app.state.provider
    await StreamConnection(websocket, services, provider).run()
