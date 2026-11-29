"""Sarvam Realtime adapter against a local mock WebSocket server (no real provider, no real
audio: payloads are synthetic bytes). The mock follows the documented protocol (2026-11-30)."""

import asyncio
import base64
import json
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from websockets.asyncio.server import ServerConnection, serve
from websockets.http11 import Request, Response

from inai_backend.asr import ProviderNotAllowed, create_provider
from inai_backend.asr.base import AsrError, AudioChunk, ResultKind
from inai_backend.asr.sarvam import MAX_FRAME_BYTES, SarvamAsrProvider, SarvamConfig

KEY = "test-key-not-a-real-secret"

Handler = Callable[[ServerConnection], Awaitable[None]]


class Mock:
    """Records what the adapter sent; ``script`` decides how the server answers."""

    def __init__(self, script: Handler, reject_status: int | None = None) -> None:
        self.script = script
        self.reject_status = reject_status
        self.paths: list[str] = []
        self.keys: list[str | None] = []
        self.frames: list[dict[str, Any]] = []

    def process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        self.paths.append(request.path)
        self.keys.append(request.headers.get("Api-Subscription-Key"))
        if self.reject_status is not None:
            return connection.respond(self.reject_status, "rejected\n")
        return None

    async def handler(self, ws: ServerConnection) -> None:
        await ws.send(json.dumps({"event": "session.begin", "request_id": "req-1"}))
        await self.script(ws)

    async def recv_json(self, ws: ServerConnection) -> dict[str, Any]:
        frame = json.loads(await ws.recv())
        self.frames.append(frame)
        return frame  # type: ignore[no-any-return]


def run(mock: Mock, body: Callable[[SarvamAsrProvider], Awaitable[Any]]) -> Any:
    async def main() -> Any:
        async with serve(mock.handler, "127.0.0.1", 0, process_request=mock.process_request) as s:
            port = s.sockets[0].getsockname()[1]
            provider = SarvamAsrProvider(
                SarvamConfig(
                    api_key=KEY,
                    base_url=f"ws://127.0.0.1:{port}",
                    connect_timeout_s=2,
                    finish_timeout_s=2,
                )
            )
            return await asyncio.wait_for(body(provider), 10)

    return asyncio.run(main())


def chunk(seq: int, size: int = 6400) -> AudioChunk:
    return AudioChunk(seq, (seq - 1) * 200, 200, True, bytes([seq % 256]) * size)


async def collect(session: Any) -> list[Any]:
    return [r async for r in session.results()]


# --- connection and authentication -----------------------------------------------------------


def test_key_only_in_header_and_documented_query() -> None:
    async def script(ws: ServerConnection) -> None:
        await mock.recv_json(ws)  # end
        await ws.send(json.dumps({"event": "session.end", "request_id": "req-1"}))

    mock = Mock(script)

    async def body(p: SarvamAsrProvider) -> None:
        s = await p.open_session("ta-IN", "pcm_s16le@16000")
        await s.finish()
        await collect(s)

    run(mock, body)
    assert mock.keys == [KEY]
    url = urlparse(mock.paths[0])
    assert url.path == "/speech-to-text-realtime/ws"
    query = parse_qs(url.query)
    assert KEY not in mock.paths[0]
    assert query["language_code"] == ["ta-IN"]
    assert query["encoding"] == ["linear16"]
    assert query["sample_rate"] == ["16000"]
    assert query["return_timestamps"] == ["true"]
    assert query["model"] == ["saaras:v4"]


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (403, "auth_failed", False),
        (401, "auth_failed", False),
        (429, "throttled", True),
        (503, "provider_internal", True),
    ],
)
def test_handshake_rejection_is_mapped(status: int, code: str, retryable: bool) -> None:
    async def script(ws: ServerConnection) -> None:
        return

    mock = Mock(script, reject_status=status)

    async def body(p: SarvamAsrProvider) -> None:
        await p.open_session("hi-IN", "pcm_s16le@16000")

    with pytest.raises(AsrError) as err:
        run(mock, body)
    assert (err.value.code, err.value.retryable) == (code, retryable)
    assert KEY not in str(err.value)


def test_connect_timeout_when_handshake_never_completes() -> None:
    async def main() -> None:
        async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await asyncio.sleep(5)
            writer.close()

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        provider = SarvamAsrProvider(
            SarvamConfig(api_key=KEY, base_url=f"ws://127.0.0.1:{port}", connect_timeout_s=0.5)
        )
        try:
            with pytest.raises(AsrError) as err:
                await provider.open_session("en-IN", "pcm_s16le@16000")
            assert err.value.code == "connect_timeout" and err.value.retryable
        finally:
            server.close()

    asyncio.run(main())


def test_connection_refused_is_retryable() -> None:
    provider = SarvamAsrProvider(
        SarvamConfig(api_key=KEY, base_url="ws://127.0.0.1:9", connect_timeout_s=1)
    )
    with pytest.raises(AsrError) as err:
        asyncio.run(provider.open_session("en-IN", "pcm_s16le@16000"))
    assert err.value.retryable


def test_unsupported_audio_format_never_connects() -> None:
    provider = SarvamAsrProvider(SarvamConfig(api_key=KEY, base_url="ws://127.0.0.1:9"))
    with pytest.raises(AsrError) as err:
        asyncio.run(provider.open_session("en-IN", "fake/any"))
    assert err.value.code == "unsupported_audio_format"


# --- streaming ------------------------------------------------------------------------------


def test_audio_is_base64_framed_split_at_the_cap_and_results_are_mapped() -> None:
    async def script(ws: ServerConnection) -> None:
        for _ in range(3):  # 2 frames for the large chunk + 1 for the small one
            await mock.recv_json(ws)
        await ws.send(json.dumps({"event": "transcript.partial", "utterance_idx": 0, "text": "va"}))
        await ws.send(
            json.dumps(
                {
                    "event": "transcript.final",
                    "utterance_idx": 0,
                    "text": "vanakkam",
                    "start_s": "0.25",
                    "end_s": "1.5",
                }
            )
        )
        await mock.recv_json(ws)  # end
        await ws.send(json.dumps({"event": "session.end", "request_id": "req-1"}))

    mock = Mock(script)

    async def body(p: SarvamAsrProvider) -> list[Any]:
        s = await p.open_session("ta-IN", "pcm_s16le@16000")
        reader = asyncio.create_task(collect(s))
        await s.send_audio(chunk(1, size=MAX_FRAME_BYTES + 100))
        await s.send_audio(chunk(2, size=3200))
        await asyncio.sleep(0.1)
        await s.finish()
        return await reader

    results = run(mock, body)
    audio = [f for f in mock.frames if f["event"] == "audio_input"]
    assert [len(base64.b64decode(f["audio"])) for f in audio] == [MAX_FRAME_BYTES, 100, 3200]
    assert mock.frames[-1] == {"event": "end"}
    assert [(r.kind, r.text) for r in results] == [
        (ResultKind.PARTIAL, "va"),
        (ResultKind.FINAL, "vanakkam"),
    ]
    final = results[1]
    assert (final.start_ms, final.end_ms, final.result_ordinal) == (250, 1500, 1)
    assert final.provider_locale == "ta-IN"


def test_malformed_and_unknown_messages_are_ignored_then_bounded() -> None:
    async def script(ws: ServerConnection) -> None:
        await ws.send("not json")
        await ws.send(json.dumps([1, 2]))
        await ws.send(json.dumps({"event": "transcript.final", "text": 5}))
        await ws.send(json.dumps({"event": "vad.speech_start", "utterance_idx": 0}))
        await ws.send(json.dumps({"event": "future.event"}))
        await ws.send(json.dumps({"event": "transcript.final", "utterance_idx": 1, "text": "ok"}))
        for _ in range(25):
            await ws.send("{broken")
        await asyncio.sleep(1)

    mock = Mock(script)

    async def body(p: SarvamAsrProvider) -> list[Any]:
        s = await p.open_session("hi-IN", "pcm_s16le@16000")
        got: list[Any] = []
        with pytest.raises(AsrError) as err:
            async for r in s.results():
                got.append(r)
        assert err.value.code == "malformed_responses"
        return got

    results = run(mock, body)
    assert [r.text for r in results] == ["ok"]


# --- provider errors, disconnects -----------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "code", "retryable"),
    [
        ({"code": "invalid_subscription_key", "status_code": 401}, "auth_failed", False),
        ({"code": "invalid_request", "status_code": 400}, "invalid_request", False),
        ({"code": "rate_limit_exceeded", "status_code": 429}, "throttled", True),
        ({"code": "internal_error", "status_code": 500}, "provider_internal", True),
    ],
)
def test_fatal_error_events_are_mapped(event: dict[str, Any], code: str, retryable: bool) -> None:
    async def script(ws: ServerConnection) -> None:
        await ws.send(json.dumps({"event": "error", "is_fatal": True, "message": "x", **event}))
        await ws.close(1011 if event["status_code"] >= 500 else 4000)

    mock = Mock(script)

    async def body(p: SarvamAsrProvider) -> None:
        s = await p.open_session("kn-IN", "pcm_s16le@16000")
        await collect(s)

    with pytest.raises(AsrError) as err:
        run(mock, body)
    assert (err.value.code, err.value.retryable) == (code, retryable)


def test_non_fatal_error_keeps_the_session_open() -> None:
    async def script(ws: ServerConnection) -> None:
        await ws.send(
            json.dumps(
                {"event": "error", "is_fatal": False, "code": "chunk_too_large", "message": "x"}
            )
        )
        await ws.send(
            json.dumps({"event": "transcript.final", "utterance_idx": 0, "text": "still here"})
        )
        await ws.send(json.dumps({"event": "session.end", "request_id": "req-1"}))

    mock = Mock(script)
    results = run(mock, lambda p: _open_and_collect(p))
    assert [r.text for r in results] == ["still here"]


@pytest.mark.parametrize(
    ("close", "code"), [(1011, "provider_internal"), (4000, "invalid_request"), (1003, "throttled")]
)
def test_close_codes_without_error_event_are_mapped(close: int, code: str) -> None:
    async def script(ws: ServerConnection) -> None:
        await ws.close(close)

    with pytest.raises(AsrError) as err:
        run(Mock(script), lambda p: _open_and_collect(p))
    assert err.value.code == code


def test_inactivity_close_ends_the_session_without_an_error() -> None:
    async def script(ws: ServerConnection) -> None:
        await ws.send(json.dumps({"event": "transcript.final", "utterance_idx": 0, "text": "bye"}))
        await ws.send(
            json.dumps(
                {
                    "event": "error",
                    "is_fatal": True,
                    "code": "inactivity_timeout",
                    "message": "x",
                    "status_code": 408,
                }
            )
        )
        await ws.close(1008)

    results = run(Mock(script), lambda p: _open_and_collect(p))
    assert [r.text for r in results] == ["bye"]


def test_abrupt_disconnect_is_a_retryable_error_and_sending_after_it_fails() -> None:
    async def script(ws: ServerConnection) -> None:
        ws.transport.abort()  # no close frame

    mock = Mock(script)

    async def body(p: SarvamAsrProvider) -> None:
        s = await p.open_session("ml-IN", "pcm_s16le@16000")
        with pytest.raises(AsrError) as err:
            await collect(s)
        assert err.value.code == "disconnected" and err.value.retryable
        with pytest.raises(AsrError):
            await s.send_audio(chunk(1))

    run(mock, body)


def test_finish_gives_up_after_its_timeout_if_the_provider_never_ends() -> None:
    async def script(ws: ServerConnection) -> None:
        await mock.recv_json(ws)  # end, then silence
        await asyncio.sleep(5)

    mock = Mock(script)

    async def body(p: SarvamAsrProvider) -> list[Any]:
        s = await p.open_session("te-IN", "pcm_s16le@16000")
        await s.finish()
        return await collect(s)

    assert run(mock, body) == []


async def _open_and_collect(p: SarvamAsrProvider) -> list[Any]:
    s = await p.open_session("en-IN", "pcm_s16le@16000")
    return await collect(s)


# --- configuration safety -------------------------------------------------------------------


def test_factory_refuses_sarvam_until_terms_are_verified_and_never_needs_a_key_for_fake() -> None:
    with pytest.raises(ProviderNotAllowed):
        create_provider("sarvam", env={})
    with pytest.raises(ProviderNotAllowed):
        create_provider("sarvam", env={"INAI_SARVAM_API_KEY": KEY})
    with pytest.raises(ProviderNotAllowed):
        create_provider("sarvam", env={"INAI_SARVAM_DATA_TERMS_VERIFIED": "true"})
    assert create_provider("fake", env={}).capabilities.provider_id == "fake"


def test_key_never_appears_in_repr_and_capabilities_are_declared() -> None:
    provider = SarvamAsrProvider(SarvamConfig(api_key=KEY))
    assert KEY not in repr(SarvamConfig(api_key=KEY))
    caps = provider.capabilities
    assert caps.audio_formats == ("pcm_s16le@16000", "pcm_s16le@8000")
    assert caps.max_session_duration_s is None  # undocumented: no duration rotation
    assert caps.idle_timeout_s == 60.0
    assert caps.supports_partials and caps.supports_segment_offsets


def test_shipped_catalog_does_not_verify_any_sarvam_language() -> None:
    from inai_backend.config import DEFAULT_CATALOG_PATH
    from inai_backend.languages.catalog import LanguageCatalog

    assert LanguageCatalog.load(DEFAULT_CATALOG_PATH, "sarvam", None).verified() == []
