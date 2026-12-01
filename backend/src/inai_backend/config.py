"""Runtime configuration, read from environment variables.

Values that the specification says must be set by measurement or explicit decision (for example
the reconnect grace window) have no default: the server refuses to start without them.
Nothing here is a secret; the database URL may contain a password and is never logged.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from inai_backend.streaming.limits import StreamLimitSettings

DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent / "languages" / "catalog.json"


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} must be set")
    return value


def _positive_float(env: Mapping[str, str], name: str, default: float | None = None) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        if default is None:
            raise ConfigError(f"{name} must be set (no default is defined for it)")
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number") from exc
    if value <= 0:
        raise ConfigError(f"{name} must be positive")
    return value


def _positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if value <= 0:
        raise ConfigError(f"{name} must be positive")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str
    asr_provider: str
    # Reconnect grace window for an unexpectedly disconnected stream (A11). Set by reconnect
    # testing; deliberately has no default.
    reconnect_grace_s: float
    firebase_project_id: str | None = None
    asr_region: str | None = None
    language_catalog_path: Path = DEFAULT_CATALOG_PATH
    ws_auth_timeout_s: float = 10.0
    max_chunk_bytes: int = 256 * 1024
    outbound_queue_size: int = 256
    clock_skew_threshold_ms: int = 5_000
    expiry_sweep_interval_s: float = 5.0
    message_page_limit: int = 200
    # Sync tombstones older than this are pruned; older pull cursors get cursor_expired (A4).
    tombstone_retention_days: int = 30
    # Must exceed the Firebase ID-token lifetime (one hour) so deleted accounts stay deleted.
    deleted_account_guard_hours: int = 24
    maintenance_interval_s: float = 3600.0
    sync_page_limit: int = 500
    search_page_limit: int = 50
    # Planned provider rotation starts this long before the adapter's max session duration
    # (capped at a quarter of it). Applies only when the adapter declares a limit (T2.5).
    rotation_margin_s: float = 10.0
    # Full-Day: close a segment once it lasts this long (T6.2). None: no maximum.
    max_segment_s: float | None = None
    # Notices the user must acknowledge before recording: (consent_type, current version).
    # Required in from_env; empty only when tests construct Settings directly for unrelated
    # behaviour (consent enforcement has its own tests).
    required_notices: tuple[tuple[str, str], ...] = ()
    # "dev" allows development-only collaborators (fake ASR provider, Firebase Auth emulator).
    environment: str = "production"
    # WebSocket connection and event limits (audit S9). Initial abuse bounds; tune by measurement.
    stream_limits: StreamLimitSettings = field(default_factory=StreamLimitSettings)

    def __post_init__(self) -> None:
        if self.stream_limits.audio_bytes_burst < self.max_chunk_bytes:
            # A maximum-size chunk would never fit and every recording would be refused.
            raise ConfigError("INAI_WS_AUDIO_BYTES_BURST must be at least INAI_MAX_CHUNK_BYTES")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        e = os.environ if env is None else env
        catalog = e.get("INAI_LANGUAGE_CATALOG_PATH", "").strip()
        return cls(
            database_url=_required(e, "INAI_DATABASE_URL"),
            asr_provider=_required(e, "INAI_ASR_PROVIDER"),
            reconnect_grace_s=_positive_float(e, "INAI_RECONNECT_GRACE_S"),
            firebase_project_id=e.get("INAI_FIREBASE_PROJECT_ID", "").strip() or None,
            asr_region=e.get("INAI_ASR_REGION", "").strip() or None,
            language_catalog_path=Path(catalog) if catalog else DEFAULT_CATALOG_PATH,
            ws_auth_timeout_s=_positive_float(e, "INAI_WS_AUTH_TIMEOUT_S", 10.0),
            max_chunk_bytes=_positive_int(e, "INAI_MAX_CHUNK_BYTES", 256 * 1024),
            outbound_queue_size=_positive_int(e, "INAI_OUTBOUND_QUEUE_SIZE", 256),
            clock_skew_threshold_ms=_positive_int(e, "INAI_CLOCK_SKEW_THRESHOLD_MS", 5_000),
            expiry_sweep_interval_s=_positive_float(e, "INAI_EXPIRY_SWEEP_INTERVAL_S", 5.0),
            message_page_limit=_positive_int(e, "INAI_MESSAGE_PAGE_LIMIT", 200),
            tombstone_retention_days=_positive_int(e, "INAI_TOMBSTONE_RETENTION_DAYS", 30),
            deleted_account_guard_hours=_positive_int(e, "INAI_DELETED_ACCOUNT_GUARD_HOURS", 24),
            maintenance_interval_s=_positive_float(e, "INAI_MAINTENANCE_INTERVAL_S", 3600.0),
            rotation_margin_s=_positive_float(e, "INAI_ROTATION_MARGIN_S", 10.0),
            max_segment_s=(
                _positive_float(e, "INAI_MAX_SEGMENT_S")
                if e.get("INAI_MAX_SEGMENT_S", "").strip()
                else None
            ),
            required_notices=(
                ("privacy_notice", _version(e, "INAI_PRIVACY_NOTICE_VERSION")),
                ("recording_responsibility", _version(e, "INAI_RECORDING_NOTICE_VERSION")),
            ),
            environment=_environment(e),
            stream_limits=_stream_limits(e),
        )


def _stream_limits(env: Mapping[str, str]) -> StreamLimitSettings:
    d = StreamLimitSettings()
    return StreamLimitSettings(
        max_pending_auth=_positive_int(env, "INAI_WS_MAX_PENDING_AUTH", d.max_pending_auth),
        max_connections_per_user=_positive_int(
            env, "INAI_WS_MAX_CONNECTIONS_PER_USER", d.max_connections_per_user
        ),
        user_connects_per_minute=_positive_int(
            env, "INAI_WS_USER_CONNECTS_PER_MINUTE", d.user_connects_per_minute
        ),
        text_burst=_positive_int(env, "INAI_WS_TEXT_BURST", d.text_burst),
        text_per_s=_positive_float(env, "INAI_WS_TEXT_PER_S", d.text_per_s),
        audio_frames_burst=_positive_int(env, "INAI_WS_AUDIO_FRAMES_BURST", d.audio_frames_burst),
        audio_frames_per_s=_positive_float(env, "INAI_WS_AUDIO_FRAMES_PER_S", d.audio_frames_per_s),
        audio_bytes_burst=_positive_int(env, "INAI_WS_AUDIO_BYTES_BURST", d.audio_bytes_burst),
        audio_bytes_per_s=_positive_int(env, "INAI_WS_AUDIO_BYTES_PER_S", d.audio_bytes_per_s),
    )


def _version(env: Mapping[str, str], name: str) -> str:
    value = _required(env, name)
    if len(value) > 64:
        raise ConfigError(f"{name} must be at most 64 characters")
    return value


def _environment(env: Mapping[str, str]) -> str:
    value = env.get("INAI_ENV", "").strip() or "production"
    if value not in ("production", "staging", "dev"):
        raise ConfigError("INAI_ENV must be production, staging or dev")
    return value
