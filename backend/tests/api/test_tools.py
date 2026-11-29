"""Prompt 9: edit/revert, rename, bookmarks, delete, split/merge, export, search, sync and
account deletion. All text is synthetic."""

import datetime as dt
import uuid

import pytest

from inai_backend import transcripts
from inai_backend.db.session import Database
from tests.api.support import Harness, StreamSocket, bearer, open_stream

A = "alice"
B = "bob"


def _detail(h: Harness, cid: uuid.UUID, subject: str = A) -> dict:  # type: ignore[type-arg]
    response = h.client.get(f"/v1/conversations/{cid}", headers=bearer(subject))
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def _edit(h: Harness, mid: uuid.UUID, new: str | None, expected: str | None, subject: str = A):  # type: ignore[no-untyped-def]
    return h.client.patch(
        f"/v1/transcript-messages/{mid}",
        json={"edited_text": new, "expected_edited_text": expected},
        headers=bearer(subject),
    )


# --- edit and revert -------------------------------------------------------------------------


def test_edit_and_revert_keep_original_text(harness: Harness) -> None:
    cid = harness.conversation(A)
    mid = harness.message(A, cid, "helo wrld", 1)
    edited = _edit(harness, mid, "hello world", None)
    assert edited.status_code == 200
    body = edited.json()
    assert (body["text"], body["original_text"], body["edited_text"]) == (
        "hello world",
        "helo wrld",
        "hello world",
    )
    assert body["edited_at"] is not None
    reverted = _edit(harness, mid, None, "hello world").json()
    assert (reverted["text"], reverted["edited_text"]) == ("helo wrld", None)
    assert harness.scalar("SELECT original_text FROM transcript_messages") == "helo wrld"


def test_edit_conflict_returns_current_value_and_changes_nothing(harness: Harness) -> None:
    cid = harness.conversation(A)
    mid = harness.message(A, cid, "original", 1)
    assert _edit(harness, mid, "first device", None).status_code == 200
    conflict = _edit(harness, mid, "second device", None)
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "edit_conflict"
    assert conflict.json()["current"]["edited_text"] == "first device"
    assert harness.scalar("SELECT edited_text FROM transcript_messages") == "first device"
    # Re-sending the value that is already stored succeeds (retry after a lost response).
    assert _edit(harness, mid, "first device", None).status_code == 200


def test_edit_validation_and_ownership(harness: Harness) -> None:
    cid = harness.conversation(A)
    mid = harness.message(A, cid, "original", 1)
    assert _edit(harness, mid, "   ", None).status_code == 422
    assert _edit(harness, mid, "x" * 10_001, None).status_code == 422
    other = _edit(harness, mid, "stolen", None, subject=B)
    assert other.status_code == 404
    missing = harness.client.patch(
        f"/v1/transcript-messages/{mid}", json={"edited_text": "x"}, headers=bearer(A)
    )
    assert missing.status_code == 422  # expected_edited_text is required (CAS)


def test_search_follows_the_displayed_text(harness: Harness) -> None:
    cid = harness.conversation(A)
    mid = harness.message(A, cid, "meet at the stashun", 1)
    _edit(harness, mid, "meet at the station", None)
    found = harness.client.get("/v1/search?q=STATION", headers=bearer(A)).json()["results"]
    assert [r["message_id"] for r in found] == [str(mid)]
    assert harness.client.get("/v1/search?q=stashun", headers=bearer(A)).json()["results"] == []


# --- rename and bookmarks --------------------------------------------------------------------


def test_rename_is_compare_and_set(harness: Harness) -> None:
    cid = harness.conversation(A)
    url = f"/v1/conversations/{cid}"
    ok = harness.client.patch(
        url, json={"title": "Doctor", "expected_title": None}, headers=bearer(A)
    )
    assert ok.json()["title"] == "Doctor"
    stale = harness.client.patch(
        url, json={"title": "Clinic", "expected_title": None}, headers=bearer(A)
    )
    assert stale.status_code == 409
    assert stale.json()["current"]["title"] == "Doctor"
    assert (
        harness.client.patch(
            url, json={"title": "x", "expected_title": "Doctor"}, headers=bearer(B)
        ).status_code
        == 404
    )


def test_bookmarks_are_idempotent_and_leave_tombstones(harness: Harness) -> None:
    cid = harness.conversation(A)
    mid = harness.message(A, cid, "important", 1)
    url = f"/v1/transcript-messages/{mid}/bookmark"
    first = harness.client.put(url, json={"note": "call back"}, headers=bearer(A))
    again = harness.client.put(url, json={"note": "call back today"}, headers=bearer(A))
    assert first.status_code == again.status_code == 200
    assert first.json()["id"] == again.json()["id"]
    assert harness.scalar("SELECT note FROM transcript_bookmarks") == "call back today"
    assert harness.client.delete(url, headers=bearer(A)).status_code == 204
    assert harness.client.delete(url, headers=bearer(A)).status_code == 204
    assert (
        harness.scalar("SELECT count(*) FROM sync_tombstones WHERE entity_type = 'bookmark'") == 1
    )
    assert harness.client.put(url, headers=bearer(B)).status_code == 404


# --- delete ----------------------------------------------------------------------------------


def test_delete_purges_content_and_writes_content_free_tombstones(harness: Harness) -> None:
    cid = harness.conversation(A)
    mid = harness.message(A, cid, "private words", 1)
    harness.client.put(f"/v1/transcript-messages/{mid}/bookmark", headers=bearer(A))
    assert harness.client.delete(f"/v1/conversations/{cid}", headers=bearer(B)).status_code == 404
    assert harness.client.delete(f"/v1/conversations/{cid}", headers=bearer(A)).status_code == 204
    assert harness.scalar("SELECT count(*) FROM transcript_messages") == 0
    kinds = {r.entity_type for r in harness.rows("SELECT entity_type FROM sync_tombstones")}
    assert kinds == {"conversation", "message", "bookmark"}
    columns = {
        r.column_name
        for r in harness.rows(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'sync_tombstones' AND table_schema = current_schema()"
        )
    }
    assert columns == {
        "user_id",
        "entity_type",
        "entity_id",
        "merged_into_id",
        "sync_rev",
        "deleted_at",
    }
    assert harness.client.get(f"/v1/conversations/{cid}", headers=bearer(A)).status_code == 404


def test_a_conversation_being_recorded_cannot_be_deleted(harness: Harness) -> None:
    stream_id, cid = uuid.uuid4(), uuid.uuid4()
    cm, _, _ = open_stream(harness, A, stream_id, cid)
    try:
        response = harness.client.delete(f"/v1/conversations/{cid}", headers=bearer(A))
        assert response.status_code == 409
        assert response.json()["code"] == "conversation_recording"
    finally:
        cm.__exit__(None, None, None)


# --- split and merge -------------------------------------------------------------------------


def test_split_moves_later_messages_and_keeps_ids_timestamps_and_bookmarks(
    harness: Harness,
) -> None:
    cid = harness.conversation(A)
    ids = [harness.message(A, cid, f"line {i}", i) for i in range(4)]
    harness.client.put(f"/v1/transcript-messages/{ids[3]}/bookmark", headers=bearer(A))
    before = {m["id"]: m["started_at"] for m in _detail(harness, cid)["messages"]}
    response = harness.client.post(
        f"/v1/conversations/{cid}/split", json={"at_message_id": str(ids[2])}, headers=bearer(A)
    )
    assert response.status_code == 201, response.text
    new_id = uuid.UUID(response.json()["new_conversation"]["id"])
    assert response.json()["moved_messages"] == 2
    assert [m["id"] for m in _detail(harness, cid)["messages"]] == [str(i) for i in ids[:2]]
    moved = _detail(harness, new_id)["messages"]
    assert [m["id"] for m in moved] == [str(i) for i in ids[2:]]
    assert all(before[m["id"]] == m["started_at"] for m in moved)
    assert harness.scalar("SELECT transcript_message_id FROM transcript_bookmarks") == ids[3]
    assert response.json()["new_conversation"]["source"] == "specific"


def test_split_at_the_first_message_is_refused(harness: Harness) -> None:
    cid = harness.conversation(A)
    first = harness.message(A, cid, "only", 1)
    response = harness.client.post(
        f"/v1/conversations/{cid}/split", json={"at_message_id": str(first)}, headers=bearer(A)
    )
    assert response.status_code == 409
    other = harness.client.post(
        f"/v1/conversations/{cid}/split", json={"at_message_id": str(first)}, headers=bearer(B)
    )
    assert other.status_code == 404


def test_split_retry_with_the_same_idempotency_key_returns_the_same_result(
    harness: Harness,
) -> None:
    cid = harness.conversation(A)
    ids = [harness.message(A, cid, f"line {i}", i) for i in range(3)]
    headers = {**bearer(A), "Idempotency-Key": str(uuid.uuid4())}
    body = {"at_message_id": str(ids[1])}
    first = harness.client.post(f"/v1/conversations/{cid}/split", json=body, headers=headers)
    retry = harness.client.post(f"/v1/conversations/{cid}/split", json=body, headers=headers)
    assert first.status_code == 201
    assert retry.status_code == 200
    assert retry.json()["new_conversation"]["id"] == first.json()["new_conversation"]["id"]
    assert harness.scalar("SELECT count(*) FROM conversations") == 2


def test_split_of_a_live_conversation_reroutes_new_finals_without_duplicates(
    harness: Harness,
) -> None:
    stream_id, cid = uuid.uuid4(), uuid.uuid4()
    cm, ws, _ = open_stream(harness, A, stream_id, cid)
    try:
        for seq in (1, 2, 3, 4, 5, 6):
            ws.send_chunk(stream_id, seq)
        ws.recv_until("transcript.final")
        ws.recv_until("transcript.final")
        messages = _detail(harness, cid)["messages"]
        assert len(messages) == 2
        split = harness.client.post(
            f"/v1/conversations/{cid}/split",
            json={"at_message_id": messages[1]["id"]},
            headers=bearer(A),
        )
        assert split.status_code == 201, split.text
        new_id = split.json()["new_conversation"]["id"]
        for seq in (7, 8, 9):
            ws.send_chunk(stream_id, seq)
        final = ws.recv_until("transcript.final")
        assert final["conversation_id"] == new_id
    finally:
        cm.__exit__(None, None, None)
    assert len(_detail(harness, cid)["messages"]) == 1
    assert len(_detail(harness, uuid.UUID(new_id))["messages"]) == 2
    assert harness.scalar("SELECT status FROM conversations WHERE id = :c", c=cid) == "completed"
    # A retried final with an existing event key is ignored, wherever its message now lives.
    user = harness.user_id(A)
    db = Database(harness.engine)
    key = harness.scalar(
        "SELECT source_event_key FROM transcript_messages ORDER BY started_at LIMIT 1"
    )
    from inai_backend.streaming import service
    from inai_backend.streaming.timeline import MessageTiming, TimestampSource

    timing = MessageTiming(
        started_at=dt.datetime.now(dt.UTC),
        ended_at=dt.datetime.now(dt.UTC),
        source=TimestampSource.SERVER_RECEIVED,
        sequence_number=None,
    )
    retried = db.run(
        lambda s: service.persist_final(
            s,
            user,
            stream_id,
            source_event_key=key,
            original_text="duplicate",
            timing=timing,
            language="en",
            provider_locale="fake-en",
            confidence=None,
        )
    )
    assert retried is not None and not retried.created
    assert harness.scalar("SELECT count(*) FROM transcript_messages") == 3


def test_merge_keeps_the_earlier_conversation_and_tombstones_the_other(harness: Harness) -> None:
    first = harness.conversation(A)
    second = harness.conversation(A)
    harness.execute(
        "UPDATE conversations SET started_at = started_at + interval '1 hour', title = 'later'"
        " WHERE id = :c",
        c=second,
    )
    a = harness.message(A, first, "one", 1)
    b = harness.message(A, second, "two", 3700)
    harness.client.put(f"/v1/transcript-messages/{b}/bookmark", headers=bearer(A))
    response = harness.client.post(
        f"/v1/conversations/{second}/merge",
        json={"other_conversation_id": str(first)},
        headers=bearer(A),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["conversation"]["id"] == str(first)
    assert body["other_title"] == "later"
    assert [m["id"] for m in _detail(harness, first)["messages"]] == [str(a), str(b)]
    tomb = harness.rows("SELECT entity_id, merged_into_id FROM sync_tombstones")
    assert [(t.entity_id, t.merged_into_id) for t in tomb] == [(second, first)]
    assert harness.scalar("SELECT count(*) FROM transcript_bookmarks") == 1


def test_merge_requires_the_same_day_and_owner(harness: Harness) -> None:
    today = harness.conversation(A, "2026-11-26")
    tomorrow = harness.conversation(A, "2026-11-27")
    theirs = harness.conversation(B)
    url = f"/v1/conversations/{today}/merge"
    assert (
        harness.client.post(
            url, json={"other_conversation_id": str(tomorrow)}, headers=bearer(A)
        ).json()["code"]
        == "merge_not_allowed"
    )
    assert (
        harness.client.post(
            url, json={"other_conversation_id": str(theirs)}, headers=bearer(A)
        ).status_code
        == 404
    )
    assert (
        harness.client.post(
            url, json={"other_conversation_id": str(today)}, headers=bearer(A)
        ).status_code
        == 422
    )


# --- export ----------------------------------------------------------------------------------


def test_export_uses_displayed_text_local_times_and_shows_gaps(harness: Harness) -> None:
    cid = harness.conversation(A)
    mid = harness.message(A, cid, "helo", 0)
    harness.message(A, cid, "second line", 2)
    _edit(harness, mid, "hello", None)
    response = harness.client.get(f"/v1/conversations/{cid}/export", headers=bearer(A))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "attachment" in response.headers["content-disposition"]
    lines = response.text.splitlines()
    assert lines[0] == "Inai transcript export (format 1)"
    assert "[15:30:00] hello (edited)" in lines  # 10:00 UTC is 15:30 in Asia/Kolkata
    assert "helo" not in response.text
    with_original = harness.client.get(
        f"/v1/conversations/{cid}/export?include_original=true", headers=bearer(A)
    ).text
    assert "    Original: helo" in with_original.splitlines()
    assert (
        harness.client.get(f"/v1/conversations/{cid}/export", headers=bearer(B)).status_code == 404
    )


# --- search ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stored", "query"),
    [
        ("\u0b87\u0ba9\u0bcd\u0bb1\u0bc1 \u0bae\u0bb4\u0bc8", "\u0bae\u0bb4"),  # Tamil
        (
            "\u0c08 \u0c30\u0c4b\u0c1c\u0c41 \u0c35\u0c30\u0c4d\u0c37\u0c02",
            "\u0c35\u0c30\u0c4d\u0c37",
        ),  # Telugu
        ("\u0c87\u0c82\u0ca6\u0cc1 \u0cae\u0cb3\u0cc6", "\u0cae\u0cb3\u0cc6"),  # Kannada
        (
            "\u0d07\u0d28\u0d4d\u0d28\u0d4d \u0d2e\u0d34\u0d2f\u0d3e\u0d23\u0d4d",
            "\u0d2e\u0d34",
        ),  # Malayalam
        (
            "\u0906\u091c \u092c\u093e\u0930\u093f\u0936 \u0939\u0948",
            "\u092c\u093e\u0930\u093f\u0936",
        ),  # Hindi
        ("It is Raining today", "raining"),  # Latin, case folded
    ],
)
def test_search_matches_substrings_in_each_script(
    harness: Harness, stored: str, query: str
) -> None:
    cid = harness.conversation(A)
    harness.message(A, cid, stored, 1)
    results = harness.client.get("/v1/search", params={"q": query}, headers=bearer(A)).json()
    assert len(results["results"]) == 1


def test_like_pattern_escapes_wildcards() -> None:
    assert transcripts._like_pattern("50%_a\\b") == "%50\\%\\_a\\\\b%"


def test_search_is_scoped_escapes_wildcards_and_paginates(harness: Harness) -> None:
    mine = harness.conversation(A)
    theirs = harness.conversation(B)
    for i in range(3):
        harness.message(A, mine, f"budget item {i}", i)
    harness.message(B, theirs, "budget secret", 1)
    harness.message(A, mine, "100% sure", 10)
    page = harness.client.get("/v1/search?q=budget&limit=2", headers=bearer(A)).json()
    assert len(page["results"]) == 2 and page["next_cursor"]
    rest = harness.client.get(
        "/v1/search",
        params={"q": "budget", "limit": 2, "cursor": page["next_cursor"]},
        headers=bearer(A),
    ).json()
    assert len(rest["results"]) == 1 and rest["next_cursor"] is None
    assert all("secret" not in r["text"] for r in page["results"] + rest["results"])
    # Punctuation-only queries normalise to nothing (LIKE wildcards are also escaped).
    pct = harness.client.get("/v1/search", params={"q": "%_"}, headers=bearer(A))
    assert pct.status_code == 422 and pct.json()["code"] == "invalid_query"
    assert (
        harness.client.get("/v1/search?q=budget&cursor=bad", headers=bearer(A)).status_code == 400
    )


# --- sync ------------------------------------------------------------------------------------


def _pull(h: Harness, cursor: int, limit: int = 500, subject: str = A) -> dict:  # type: ignore[type-arg]
    response = h.client.get(
        "/v1/sync/changes", params={"cursor": cursor, "limit": limit}, headers=bearer(subject)
    )
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def test_sync_pull_pages_through_every_change_once(harness: Harness) -> None:
    cid = harness.conversation(A)
    ids = [harness.message(A, cid, f"m{i}", i) for i in range(5)]
    _edit(harness, ids[0], "edited", None)
    seen_messages: list[str] = []
    seen_revs: list[int] = []
    cursor = 0
    while True:
        page = _pull(harness, cursor, limit=2)
        seen_messages += [m["id"] for m in page["messages"]]
        revs = [c["sync_rev"] for c in page["conversations"]] + [
            m["sync_rev"] for m in page["messages"]
        ]
        seen_revs += revs
        assert all(r > cursor for r in revs)
        cursor = page["next_cursor"]
        if not page["has_more"]:
            break
    assert sorted(seen_messages) == sorted(str(i) for i in ids)
    assert len(seen_revs) == len(set(seen_revs))
    assert _pull(harness, cursor)["messages"] == []
    assert _pull(harness, 0, subject=B)["messages"] == []


def test_sync_reports_tombstones_and_merges(harness: Harness) -> None:
    cid = harness.conversation(A)
    harness.message(A, cid, "x", 1)
    cursor = _pull(harness, 0)["next_cursor"]
    harness.client.delete(f"/v1/conversations/{cid}", headers=bearer(A))
    page = _pull(harness, cursor)
    kinds = sorted(t["entity_type"] for t in page["tombstones"])
    assert kinds == ["conversation", "message"]
    assert page["messages"] == [] and page["conversations"] == []


def test_cursor_older_than_pruned_tombstones_is_expired(harness: Harness) -> None:
    cid = harness.conversation(A)
    old_cursor = _pull(harness, 0)["next_cursor"]
    harness.client.delete(f"/v1/conversations/{cid}", headers=bearer(A))
    harness.execute("UPDATE sync_tombstones SET deleted_at = deleted_at - interval '40 days'")
    Database(harness.engine).run(
        lambda s: transcripts.prune_tombstones(s, dt.datetime.now(dt.UTC), dt.timedelta(days=30))
    )
    expired = harness.client.get(f"/v1/sync/changes?cursor={old_cursor}", headers=bearer(A))
    assert expired.status_code == 410
    assert expired.json()["code"] == "cursor_expired"
    assert harness.client.get("/v1/sync/changes?cursor=0", headers=bearer(A)).status_code == 200


# --- account deletion and revocation ---------------------------------------------------------


def test_account_deletion_removes_everything_and_blocks_reprovisioning(harness: Harness) -> None:
    cid = harness.conversation(A)
    mid = harness.message(A, cid, "private", 1)
    harness.client.put(f"/v1/transcript-messages/{mid}/bookmark", headers=bearer(A))
    keep = harness.conversation(B)
    assert harness.client.delete("/v1/me", headers=bearer(A)).status_code == 204
    assert harness.directory is not None and harness.directory.deleted == [A]
    user_tables = [
        "transcript_messages",
        "conversations",
        "transcript_bookmarks",
        "sync_tombstones",
        "processed_operations",
        "stream_checkpoints",
        "capture_gaps",
    ]
    bob = harness.user_id(B)
    for table in user_tables:
        # Fixed table names from the list above; only bob's rows may remain.
        query = f"SELECT count(*) FROM {table} WHERE user_id <> :b"  # noqa: S608
        assert harness.scalar(query, b=bob) == 0, table
    assert harness.scalar("SELECT count(*) FROM users WHERE auth_subject = 'alice'") == 0
    guard = harness.scalar("SELECT subject_hash FROM deleted_accounts")
    assert guard is not None and "alice" not in guard
    # A still-valid token must not silently create a new empty account.
    again = harness.client.get("/v1/me", headers=bearer(A))
    assert again.status_code == 401 and again.json()["code"] == "account_deleted"
    assert harness.scalar("SELECT count(*) FROM users WHERE auth_subject = 'alice'") == 0
    assert _detail(harness, keep, subject=B)["id"] == str(keep)


def test_account_deletion_completes_on_retry_when_firebase_was_unreachable(
    harness: Harness,
) -> None:
    harness.conversation(A)
    assert harness.directory is not None
    harness.directory.fail = True
    first = harness.client.delete("/v1/me", headers=bearer(A))
    assert first.status_code == 503
    assert first.json()["code"] == "account_deletion_incomplete"
    assert harness.scalar("SELECT count(*) FROM conversations") == 0
    harness.directory.fail = False
    assert harness.client.delete("/v1/me", headers=bearer(A)).status_code == 204
    assert harness.directory.deleted == [A]
    assert harness.scalar("SELECT auth_user_deleted FROM deleted_accounts") is True


def test_account_deletion_closes_the_live_stream(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, A, stream_id)
    try:
        assert harness.client.delete("/v1/me", headers=bearer(A)).status_code == 204
        ws.expect_closed("stream_ended")
    finally:
        cm.__exit__(None, None, None)


def test_revoked_user_cannot_open_or_continue_a_stream(harness: Harness) -> None:
    assert harness.verifier is not None
    harness.verifier.revoked.add(A)
    # REST reads do not check revocation (no network call per request) ...
    assert harness.client.get("/v1/me", headers=bearer(A)).status_code == 200
    # ... but the long-lived stream session does.
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.auth(f"good:{A}")
        ws.expect_closed("auth_failed")
    assert harness.verifier.revocation_checks >= 1


def test_identity_provider_outage_is_not_reported_as_a_bad_token(harness: Harness) -> None:
    assert harness.verifier is not None
    harness.verifier.unavailable = True
    response = harness.client.get("/v1/me", headers=bearer(A))
    assert response.status_code == 503
    assert response.json()["code"] == "auth_unavailable"
