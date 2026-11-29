"""REST API: authentication, ownership, validation and idempotency (T1.x, T2.x)."""

import uuid

from tests.api.support import Harness, bearer

CONVERSATION = {"local_date": "2026-11-26", "timezone": "Asia/Kolkata"}


def test_requests_without_valid_token_are_rejected(harness: Harness) -> None:
    c = harness.client
    for headers in ({}, {"Authorization": "Bearer nonsense"}, {"Authorization": "Basic abc"}):
        response = c.get("/v1/me", headers=headers)
        assert response.status_code == 401
        assert response.json()["code"] == "unauthenticated"
        assert response.headers["content-type"].startswith("application/problem+json")


def test_user_is_provisioned_from_verified_subject_only(harness: Harness) -> None:
    first = harness.client.get("/v1/me", headers=bearer("alice"))
    again = harness.client.get("/v1/me", headers=bearer("alice"))
    assert first.status_code == 200
    assert first.json()["id"] == again.json()["id"]
    assert harness.scalar("SELECT count(*) FROM users WHERE auth_subject = 'alice'") == 1


def test_languages_lists_only_verified_entries(harness: Harness) -> None:
    body = harness.client.get("/v1/languages", headers=bearer("alice")).json()
    assert [lang["code"] for lang in body["languages"]] == ["en"]
    assert body["recording_available"] is True
    assert body["audio_formats"] == ["fake/any"]


def test_create_conversation_and_retry_with_same_idempotency_key(harness: Harness) -> None:
    headers = {**bearer("alice"), "Idempotency-Key": str(uuid.uuid4())}
    first = harness.client.post("/v1/conversations", json=CONVERSATION, headers=headers)
    retry = harness.client.post("/v1/conversations", json=CONVERSATION, headers=headers)
    assert first.status_code == 201
    assert retry.status_code == 200
    assert retry.json()["id"] == first.json()["id"]
    assert harness.scalar("SELECT count(*) FROM conversations") == 1


def test_conversation_of_another_user_is_indistinguishable_from_missing(harness: Harness) -> None:
    created = harness.client.post("/v1/conversations", json=CONVERSATION, headers=bearer("alice"))
    cid = created.json()["id"]
    other = harness.client.get(f"/v1/conversations/{cid}", headers=bearer("bob"))
    missing = harness.client.get(f"/v1/conversations/{uuid.uuid4()}", headers=bearer("bob"))
    assert other.status_code == missing.status_code == 404
    assert other.json()["code"] == missing.json()["code"] == "not_found"
    assert (
        harness.client.get(f"/v1/conversations/{cid}", headers=bearer("alice")).status_code == 200
    )


def test_validation_errors_do_not_echo_submitted_values(harness: Harness) -> None:
    secret = "do-not-echo-this-value"  # noqa: S105
    response = harness.client.post(
        "/v1/conversations",
        json={"local_date": "2026-11-26", "timezone": secret},
        headers=bearer("alice"),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert secret not in response.text


def test_day_history_range_is_validated(harness: Harness) -> None:
    c, h = harness.client, bearer("alice")
    backwards = c.get("/v1/day-sessions?from=2026-11-26&to=2026-11-01", headers=h)
    too_wide = c.get("/v1/day-sessions?from=2026-01-01&to=2026-11-01", headers=h)
    ok = c.get("/v1/day-sessions?from=2026-11-01&to=2026-11-30", headers=h)
    assert backwards.status_code == 400
    assert too_wide.json()["code"] == "range_too_large"
    assert ok.status_code == 200


def test_standalone_conversation_appears_under_its_own_date(harness: Harness) -> None:
    c, h = harness.client, bearer("alice")
    created = c.post("/v1/conversations", json=CONVERSATION, headers=h).json()
    days = c.get("/v1/day-sessions?from=2026-11-26&to=2026-11-26", headers=h).json()["days"]
    assert created["id"] in str(days)
    other = c.get("/v1/day-sessions?from=2026-11-26&to=2026-11-26", headers=bearer("bob"))
    assert created["id"] not in other.text


def test_end_stream_of_unknown_or_foreign_stream_is_not_found(harness: Harness) -> None:
    response = harness.client.post(f"/v1/streams/{uuid.uuid4()}/end", headers=bearer("alice"))
    assert response.status_code == 404
