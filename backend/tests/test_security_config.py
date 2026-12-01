"""Security-relevant configuration and input bounds (T8.2). No database needed."""

import base64
import json

import pytest

from inai_backend.app import check_production_safety
from inai_backend.config import ConfigError, Settings
from inai_backend.conversations import _decode_cursor
from inai_backend.db.session import make_engine
from inai_backend.errors import ApiError
from inai_backend.streaming.protocol import (
    MAX_TEXT_MESSAGE_CHARS,
    CloseCode,
    ProtocolError,
    parse_client_text,
)

BASE_ENV = {
    "INAI_DATABASE_URL": "postgresql+psycopg://u:p@localhost/db",
    "INAI_ASR_PROVIDER": "sarvam",
    "INAI_RECONNECT_GRACE_S": "30",
    "INAI_PRIVACY_NOTICE_VERSION": "p-1",
    "INAI_RECORDING_NOTICE_VERSION": "r-1",
}


def _env(**changes: str | None) -> dict[str, str]:
    env = dict(BASE_ENV)
    for key, value in changes.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def test_notice_versions_are_required() -> None:
    for name in ("INAI_PRIVACY_NOTICE_VERSION", "INAI_RECORDING_NOTICE_VERSION"):
        with pytest.raises(ConfigError, match=name):
            Settings.from_env(_env(**{name: None}))
    settings = Settings.from_env(_env())
    assert settings.required_notices == (
        ("privacy_notice", "p-1"),
        ("recording_responsibility", "r-1"),
    )


def test_environment_defaults_to_production_and_is_validated() -> None:
    assert Settings.from_env(_env()).environment == "production"
    assert Settings.from_env(_env(INAI_ENV="dev")).environment == "dev"
    with pytest.raises(ConfigError, match="INAI_ENV"):
        Settings.from_env(_env(INAI_ENV="debug"))


def test_auth_emulator_is_refused_outside_dev() -> None:
    settings = Settings.from_env(_env())
    with pytest.raises(ConfigError, match="FIREBASE_AUTH_EMULATOR_HOST"):
        check_production_safety(settings, {"FIREBASE_AUTH_EMULATOR_HOST": "localhost:9099"})
    dev = Settings.from_env(_env(INAI_ENV="dev"))
    check_production_safety(dev, {"FIREBASE_AUTH_EMULATOR_HOST": "localhost:9099"})


def test_fake_provider_is_refused_outside_dev() -> None:
    for env_name in ("production", "staging"):
        settings = Settings.from_env(_env(INAI_ASR_PROVIDER="fake", INAI_ENV=env_name))
        with pytest.raises(ConfigError, match="fake"):
            check_production_safety(settings, {})
    check_production_safety(Settings.from_env(_env(INAI_ASR_PROVIDER="fake", INAI_ENV="dev")), {})


def test_engine_hides_statement_parameters_from_error_messages() -> None:
    engine = make_engine("postgresql+psycopg://u:p@localhost/db")
    try:
        assert engine.hide_parameters is True
    finally:
        engine.dispose()


def test_oversized_text_message_is_rejected_before_parsing() -> None:
    with pytest.raises(ProtocolError) as info:
        parse_client_text("x" * (MAX_TEXT_MESSAGE_CHARS + 1))
    assert info.value.code is CloseCode.PROTOCOL_ERROR


def _cursor(values: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(values).encode()).decode()


VALID = [
    "2026-11-26T10:00:00+00:00",
    "6f1c2d4e-1111-4222-8333-944455556666",
    3,
    "7a1c2d4e-1111-4222-8333-944455556666",
]


def test_valid_cursor_decodes() -> None:
    assert _decode_cursor(_cursor(VALID)) == VALID


@pytest.mark.parametrize(
    "values",
    [
        [1, 2, 3, 4],
        ["not-a-date", VALID[1], 3, VALID[3]],
        ["2026-11-26T10:00:00", VALID[1], 3, VALID[3]],  # no time zone
        [VALID[0], "not-a-uuid", 3, VALID[3]],
        [VALID[0], VALID[1], "3", VALID[3]],
        [VALID[0], VALID[1], True, VALID[3]],
        [VALID[0], VALID[1], -1, VALID[3]],
        [VALID[0], VALID[1], 2**63, VALID[3]],
        [VALID[0], VALID[1], 3, None],
        {"a": 1},
    ],
)
def test_malformed_cursor_is_a_client_error(values: object) -> None:
    with pytest.raises(ApiError) as info:
        _decode_cursor(_cursor(values))
    assert info.value.status == 400
