"""Idempotency-Key binding (Prompt 15, audit S16): a key is bound to the operation and target it
was first used for. Reusing it for anything else is refused instead of silently skipped."""

import uuid

from tests.api.support import Harness, bearer

A = "alice"


def _key() -> dict[str, str]:
    return {**bearer(A), "Idempotency-Key": str(uuid.uuid4())}


def _edit(h: Harness, mid: uuid.UUID, text: str, headers: dict[str, str]):  # type: ignore[no-untyped-def]
    return h.client.patch(
        f"/v1/transcript-messages/{mid}",
        json={"edited_text": text, "expected_edited_text": None},
        headers=headers,
    )


def test_retry_of_the_same_operation_returns_the_current_state(harness: Harness) -> None:
    cid = harness.conversation(A)
    mid = harness.message(A, cid, "original", 1)
    headers = _key()
    first = _edit(harness, mid, "corrected", headers)
    retry = _edit(harness, mid, "corrected", headers)
    assert first.status_code == retry.status_code == 200
    assert retry.json()["edited_text"] == "corrected"
    operation = harness.scalar("SELECT operation FROM processed_operations")
    assert operation == f"edit_message:{mid}"  # names and ids only, never the text


def test_key_reused_for_another_target_is_refused_and_changes_nothing(harness: Harness) -> None:
    cid = harness.conversation(A)
    first_mid = harness.message(A, cid, "first", 1)
    second_mid = harness.message(A, cid, "second", 2)
    headers = _key()
    assert _edit(harness, first_mid, "first edited", headers).status_code == 200
    reused = _edit(harness, second_mid, "second edited", headers)
    assert reused.status_code == 422
    assert reused.json()["code"] == "idempotency_key_reused"
    assert "second edited" not in reused.text
    edited = harness.scalar(
        "SELECT edited_text FROM transcript_messages WHERE id = :m", m=second_mid
    )
    assert edited is None


def test_key_reused_for_another_operation_is_refused(harness: Harness) -> None:
    headers = _key()
    body = {"local_date": "2026-11-26", "timezone": "Asia/Kolkata"}
    created = harness.client.post("/v1/conversations", json=body, headers=headers)
    assert created.status_code == 201
    cid = created.json()["id"]
    rename = harness.client.patch(
        f"/v1/conversations/{cid}",
        json={"title": "Renamed", "expected_title": None},
        headers=headers,
    )
    assert rename.status_code == 422
    assert rename.json()["code"] == "idempotency_key_reused"
    assert harness.scalar("SELECT title FROM conversations") is None
    deleted = harness.client.delete(f"/v1/conversations/{cid}", headers=headers)
    assert deleted.status_code == 422
    assert harness.scalar("SELECT count(*) FROM conversations") == 1


def test_create_retry_with_a_different_client_id_is_refused(harness: Harness) -> None:
    headers = _key()
    body = {"local_date": "2026-11-26", "timezone": "Asia/Kolkata"}
    first = harness.client.post(
        "/v1/conversations", json={**body, "id": str(uuid.uuid4())}, headers=headers
    )
    assert first.status_code == 201
    other = harness.client.post(
        "/v1/conversations", json={**body, "id": str(uuid.uuid4())}, headers=headers
    )
    assert other.status_code == 422
    assert harness.scalar("SELECT count(*) FROM conversations") == 1


def test_keys_are_scoped_per_user(harness: Harness) -> None:
    key = str(uuid.uuid4())
    body = {"local_date": "2026-11-26", "timezone": "Asia/Kolkata"}
    for subject in ("alice", "bob"):
        response = harness.client.post(
            "/v1/conversations", json=body, headers={**bearer(subject), "Idempotency-Key": key}
        )
        assert response.status_code == 201
    assert harness.scalar("SELECT count(*) FROM conversations") == 2


def test_keys_recorded_before_binding_keep_working(harness: Harness) -> None:
    """Rows written before migration 0004 have no operation and are accepted as before."""
    cid = harness.conversation(A)
    mid = harness.message(A, cid, "original", 1)
    key = uuid.uuid4()
    harness.execute(
        "INSERT INTO processed_operations (user_id, op_id, response_status) VALUES (:u, :o, 200)",
        u=harness.user_id(A),
        o=key,
    )
    retry = _edit(harness, mid, "ignored", {**bearer(A), "Idempotency-Key": str(key)})
    assert retry.status_code == 200
    assert retry.json()["edited_text"] is None  # treated as already processed, as before
