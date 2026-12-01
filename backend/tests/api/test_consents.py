"""Consent acknowledgement before recording (privacy notice and recording responsibility)."""

import uuid
from typing import Any

import pytest

from tests.api.support import Harness, StreamSocket, bearer, open_stream

NOTICES = (("privacy_notice", "p-1"), ("recording_responsibility", "r-1"))


@pytest.fixture
def required_notices() -> tuple[tuple[str, str], ...]:
    return NOTICES


def _accept(h: Harness, subject: str, items: list[dict[str, Any]]) -> Any:
    return h.client.post("/v1/consents", json={"consents": items}, headers=bearer(subject))


def _accept_all(h: Harness, subject: str) -> None:
    items = [{"type": kind, "notice_version": version} for kind, version in NOTICES]
    assert _accept(h, subject, items).status_code == 200


def test_me_reports_required_notices_not_yet_accepted(harness: Harness) -> None:
    body = harness.client.get("/v1/me", headers=bearer("alice")).json()
    assert body["consents"]["complete"] is False
    assert [(n["type"], n["version"], n["accepted"]) for n in body["consents"]["required"]] == [
        ("privacy_notice", "p-1", False),
        ("recording_responsibility", "r-1", False),
    ]


def test_new_stream_is_refused_without_consent(harness: Harness) -> None:
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.auth("good:alice")
        ws.recv_until("stream.auth.ok")
        ws.start(uuid.uuid4())
        ws.expect_closed("consent_required")
    assert harness.scalar("SELECT count(*) FROM stream_checkpoints") == 0
    assert harness.scalar("SELECT count(*) FROM conversations") == 0


def test_partial_consent_is_not_enough(harness: Harness) -> None:
    assert (
        _accept(harness, "alice", [{"type": "privacy_notice", "notice_version": "p-1"}]).json()[
            "complete"
        ]
        is False
    )
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.auth("good:alice")
        ws.recv_until("stream.auth.ok")
        ws.start(uuid.uuid4())
        ws.expect_closed("consent_required")


def test_stream_starts_after_consent_and_records_version_and_time(harness: Harness) -> None:
    _accept_all(harness, "alice")
    body = harness.client.get("/v1/me", headers=bearer("alice")).json()
    assert body["consents"]["complete"] is True
    rows = harness.rows(
        "SELECT consent_type, notice_version, accepted_at FROM consent_records ORDER BY 1"
    )
    assert [(r.consent_type, r.notice_version) for r in rows] == [
        ("privacy_notice", "p-1"),
        ("recording_responsibility", "r-1"),
    ]
    assert all(r.accepted_at is not None for r in rows)
    stream_id = uuid.uuid4()
    cm, _, first = open_stream(harness, "alice", stream_id)
    try:
        assert first["last_accepted_sequence"] == 0
    finally:
        cm.__exit__(None, None, None)


def test_accepting_again_is_idempotent(harness: Harness) -> None:
    _accept_all(harness, "alice")
    _accept_all(harness, "alice")
    assert harness.scalar("SELECT count(*) FROM consent_records") == 2


def test_outdated_or_unknown_notice_is_rejected(harness: Harness) -> None:
    old = _accept(harness, "alice", [{"type": "privacy_notice", "notice_version": "p-0"}])
    unknown = _accept(harness, "alice", [{"type": "marketing", "notice_version": "p-1"}])
    assert old.status_code == unknown.status_code == 409
    assert old.json()["code"] == "notice_outdated"
    assert harness.scalar("SELECT count(*) FROM consent_records") == 0


def test_consent_is_per_account(harness: Harness) -> None:
    _accept_all(harness, "alice")
    body = harness.client.get("/v1/me", headers=bearer("bob")).json()
    assert body["consents"]["complete"] is False
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.auth("good:bob")
        ws.recv_until("stream.auth.ok")
        ws.start(uuid.uuid4())
        ws.expect_closed("consent_required")


def test_consent_records_are_deleted_with_the_account(harness: Harness) -> None:
    _accept_all(harness, "alice")
    assert harness.client.delete("/v1/me", headers=bearer("alice")).status_code == 204
    assert harness.scalar("SELECT count(*) FROM consent_records") == 0


def test_consents_require_authentication(harness: Harness) -> None:
    response = harness.client.post(
        "/v1/consents", json={"consents": [{"type": "privacy_notice", "notice_version": "p-1"}]}
    )
    assert response.status_code == 401
