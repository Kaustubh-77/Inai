"""WebSocket limits, configuration and log redaction (Prompt 15). No database needed."""

import logging
import uuid

import pytest

from inai_backend.config import ConfigError, Settings
from inai_backend.log_redaction import (
    REDACTED,
    QueryStringRedactionFilter,
    install_log_redaction,
    redact_query,
)
from inai_backend.streaming.limits import StreamLimiter, StreamLimitSettings, TokenBucket

BASE_ENV = {
    "INAI_DATABASE_URL": "postgresql+psycopg://u:p@localhost/db",
    "INAI_ASR_PROVIDER": "sarvam",
    "INAI_RECONNECT_GRACE_S": "30",
    "INAI_PRIVACY_NOTICE_VERSION": "p-1",
    "INAI_RECORDING_NOTICE_VERSION": "r-1",
}


class FakeMonotonic:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_token_bucket_allows_a_burst_then_refills_at_the_rate() -> None:
    bucket = TokenBucket(capacity=3, rate=1.0, now=0.0)
    assert [bucket.take(1, 0.0) for _ in range(4)] == [True, True, True, False]
    assert bucket.take(1, 0.5) is False
    assert bucket.take(1, 1.0) is True
    # Never refills above the capacity, and a request larger than it never fits.
    assert bucket.available(1000.0) == 3
    assert bucket.take(4, 1000.0) is False


def test_token_bucket_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError):
        TokenBucket(capacity=0, rate=1.0, now=0.0)
    with pytest.raises(ValueError):
        TokenBucket(capacity=1, rate=0.0, now=0.0)


def test_pending_auth_slots_are_bounded_and_released() -> None:
    limiter = StreamLimiter(StreamLimitSettings(max_pending_auth=2), FakeMonotonic())
    assert limiter.try_enter_pending() and limiter.try_enter_pending()
    assert limiter.try_enter_pending() is False
    limiter.leave_pending()
    assert limiter.try_enter_pending() is True
    for _ in range(5):
        limiter.leave_pending()
    assert limiter.pending == 0  # never negative


def test_connections_per_user_are_bounded_per_user() -> None:
    limiter = StreamLimiter(StreamLimitSettings(max_connections_per_user=2), FakeMonotonic())
    alice, bob = uuid.uuid4(), uuid.uuid4()
    assert limiter.try_enter_user(alice) and limiter.try_enter_user(alice)
    assert limiter.try_enter_user(alice) is False
    assert limiter.try_enter_user(bob) is True  # other users are not affected
    limiter.leave_user(alice)
    assert limiter.connections(alice) == 1
    assert limiter.try_enter_user(alice) is True


def test_new_connections_per_user_are_rate_limited_over_a_minute() -> None:
    clock = FakeMonotonic()
    limiter = StreamLimiter(
        StreamLimitSettings(max_connections_per_user=100, user_connects_per_minute=3), clock
    )
    user = uuid.uuid4()
    for _ in range(3):
        assert limiter.try_enter_user(user)
        limiter.leave_user(user)
    assert limiter.try_enter_user(user) is False
    clock.t += 20.0  # one connection per 20 s at 3 per minute
    assert limiter.try_enter_user(user) is True


def test_text_budget_per_connection() -> None:
    clock = FakeMonotonic()
    rates = StreamLimiter(
        StreamLimitSettings(text_burst=2, text_per_s=1.0), clock
    ).connection_rates()
    assert rates.allow_text() and rates.allow_text()
    assert rates.allow_text() is False
    clock.t += 1.0
    assert rates.allow_text() is True


def test_audio_budget_counts_frames_and_bytes_and_a_refusal_consumes_nothing() -> None:
    clock = FakeMonotonic()
    settings = StreamLimitSettings(
        audio_frames_burst=3,
        audio_frames_per_s=1.0,
        audio_bytes_burst=1000,
        audio_bytes_per_s=100,
    )
    rates = StreamLimiter(settings, clock).connection_rates()
    assert rates.allow_audio(600) is True
    assert rates.allow_audio(600) is False  # bytes exhausted: the frame budget is untouched
    assert rates.allow_audio(200) is True
    assert rates.allow_audio(100) is True
    assert rates.allow_audio(1) is False  # frames exhausted (3 used)
    clock.t += 1.0
    assert rates.allow_audio(100) is True


def test_limits_are_configurable_and_validated() -> None:
    settings = Settings.from_env(
        {**BASE_ENV, "INAI_WS_MAX_CONNECTIONS_PER_USER": "5", "INAI_WS_TEXT_PER_S": "2.5"}
    )
    assert settings.stream_limits.max_connections_per_user == 5
    assert settings.stream_limits.text_per_s == 2.5
    assert Settings.from_env(BASE_ENV).stream_limits == StreamLimitSettings()
    with pytest.raises(ConfigError, match="INAI_WS_MAX_PENDING_AUTH"):
        Settings.from_env({**BASE_ENV, "INAI_WS_MAX_PENDING_AUTH": "0"})
    with pytest.raises(ConfigError, match="INAI_WS_AUDIO_BYTES_BURST"):
        Settings.from_env(
            {**BASE_ENV, "INAI_MAX_CHUNK_BYTES": "4096", "INAI_WS_AUDIO_BYTES_BURST": "1024"}
        )


def test_query_strings_are_redacted() -> None:
    assert redact_query("/v1/search?q=secret%20words&from=2026-11-01") == "/v1/search" + REDACTED
    assert redact_query("/v1/me") == "/v1/me"
    assert (
        redact_query('GET /v1/search?q=private HTTP/1.1" 200')
        == 'GET /v1/search?[redacted] HTTP/1.1" 200'
    )


def _record(name: str, msg: str, args: tuple[object, ...]) -> logging.LogRecord:
    return logging.LogRecord(name, logging.INFO, __file__, 1, msg, args, None)


def test_uvicorn_access_and_websocket_log_lines_carry_no_query() -> None:
    access = _record(
        "uvicorn.access",
        '%s - "%s %s HTTP/%s" %d',  # Uvicorn's access-log format
        ("127.0.0.1:50000", "GET", "/v1/search?q=private+words", "1.1", 200),
    )
    ws = _record(
        "uvicorn.error",
        '%s - "WebSocket %s" [accepted]',  # Uvicorn's WebSocket connection line
        ("127.0.0.1:50001", "/v1/stream?token=leaked"),
    )
    f = QueryStringRedactionFilter()
    for record in (access, ws):
        assert f.filter(record) is True  # records are kept, only redacted
        line = record.getMessage()
        assert "private" not in line and "leaked" not in line
        assert REDACTED in line
    assert access.getMessage() == '127.0.0.1:50000 - "GET /v1/search?[redacted] HTTP/1.1" 200'


def test_redaction_filter_is_installed_once_on_uvicorn_loggers() -> None:
    install_log_redaction()
    install_log_redaction()
    for name in ("uvicorn.access", "uvicorn.error"):
        filters = logging.getLogger(name).filters
        assert sum(isinstance(f, QueryStringRedactionFilter) for f in filters) == 1
