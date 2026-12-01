"""REST endpoints for transcript tools, sync, search, export and account deletion (Prompt 9).

All routes require a verified Firebase ID token. Mutating routes accept an ``Idempotency-Key``;
a repeated key returns the current state instead of re-applying the operation.
"""

import datetime as dt
import uuid
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Header, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import run_in_threadpool

from inai_backend import account, days, transcripts
from inai_backend.api.deps import (
    CurrentUserDep,
    ServicesDep,
    auth_unavailable,
    parse_idempotency_key,
    verify_principal,
)
from inai_backend.auth.verifier import VerifierUnavailable
from inai_backend.conversations import check_processed, operation_key, record_processed
from inai_backend.errors import ApiError, not_found
from inai_backend.streaming.protocol import CloseCode

router = APIRouter(prefix="/v1")
SPLIT_NAMESPACE = uuid.UUID("5b0f4b8e-9a63-4e8e-8f3a-2f0c3d6a1e77")
DAY_NAMESPACE = uuid.UUID("7d1c2a90-3b4e-4f5a-8c6d-9e0f1a2b3c4d")
MAX_TEXT = 10_000


def _no_blank(value: str | None) -> str | None:
    if value is not None and not value.strip():
        raise ValueError("must not be blank; use null to revert")
    return value


class EditMessage(BaseModel):
    """Both fields are required so the client always states the value it last saw (CAS)."""

    model_config = ConfigDict(extra="forbid")

    edited_text: str | None = Field(max_length=MAX_TEXT)
    expected_edited_text: str | None = Field(max_length=MAX_TEXT)

    @field_validator("edited_text")
    @classmethod
    def _edited(cls, value: str | None) -> str | None:
        return _no_blank(value)


class RenameConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(max_length=200)
    expected_title: str | None = Field(max_length=200)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        return None if value is not None and not value.strip() else value


class BookmarkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=1000)


class SplitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at_message_id: uuid.UUID
    new_conversation_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=200)


class MergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    other_conversation_id: uuid.UUID


async def _run(services: Any, fn: Any) -> Any:
    return await run_in_threadpool(services.db.run, fn)


def _already_processed(
    session: Any, user_id: uuid.UUID, op_id: uuid.UUID | None, operation: str
) -> bool:
    """True if this key was already processed for this operation; a key reused for a different
    operation is refused (``idempotency_key_reused``)."""
    return op_id is not None and check_processed(session, user_id, op_id, operation) is not None


# --- edit, revert, rename ------------------------------------------------------------------


@router.patch("/transcript-messages/{message_id}")
async def patch_message(
    message_id: uuid.UUID,
    body: EditMessage,
    user: CurrentUserDep,
    services: ServicesDep,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    op_id = parse_idempotency_key(idempotency_key)
    now = services.clock.now()
    op = operation_key("edit_message", message_id)

    def work(session: Any) -> dict[str, Any]:
        if _already_processed(session, user.id, op_id, op):
            return transcripts.get_message(session, user.id, message_id)
        row = transcripts.edit_message(
            session, user.id, message_id, body.edited_text, body.expected_edited_text, now
        )
        if op_id is not None:
            record_processed(session, user.id, op_id, 200, op)
        return row

    result: dict[str, Any] = await _run(services, work)
    return result


@router.patch("/conversations/{conversation_id}")
async def patch_conversation(
    conversation_id: uuid.UUID,
    body: RenameConversation,
    user: CurrentUserDep,
    services: ServicesDep,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    op_id = parse_idempotency_key(idempotency_key)
    op = operation_key("rename_conversation", conversation_id)

    def work(session: Any) -> dict[str, Any]:
        if _already_processed(session, user.id, op_id, op):
            row = transcripts._conversation_out(session, user.id, conversation_id)
            if row is None:
                raise not_found()
            return row  # type: ignore[no-any-return]
        row = transcripts.rename_conversation(
            session, user.id, conversation_id, body.title, body.expected_title
        )
        if op_id is not None:
            record_processed(session, user.id, op_id, 200, op)
        return row

    result: dict[str, Any] = await _run(services, work)
    return result


# --- bookmarks -----------------------------------------------------------------------------


@router.put("/transcript-messages/{message_id}/bookmark")
async def put_bookmark(
    message_id: uuid.UUID,
    user: CurrentUserDep,
    services: ServicesDep,
    body: BookmarkBody | None = None,
) -> dict[str, Any]:
    note = body.note if body is not None else None
    result: dict[str, Any] = await _run(
        services, lambda s: transcripts.put_bookmark(s, user.id, message_id, note)
    )
    return result


@router.delete("/transcript-messages/{message_id}/bookmark", status_code=204)
async def delete_bookmark(
    message_id: uuid.UUID, user: CurrentUserDep, services: ServicesDep
) -> Response:
    await _run(services, lambda s: transcripts.delete_bookmark(s, user.id, message_id))
    return Response(status_code=204)


# --- delete --------------------------------------------------------------------------------


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: uuid.UUID,
    user: CurrentUserDep,
    services: ServicesDep,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> Response:
    op_id = parse_idempotency_key(idempotency_key)
    op = operation_key("delete_conversation", conversation_id)

    def work(session: Any) -> None:
        if _already_processed(session, user.id, op_id, op):
            return
        transcripts.delete_conversation(session, user.id, conversation_id)
        if op_id is not None:
            record_processed(session, user.id, op_id, 204, op)

    await _run(services, work)
    return Response(status_code=204)


@router.delete("/day-sessions/{day_id}", status_code=204)
async def delete_day(
    day_id: uuid.UUID,
    user: CurrentUserDep,
    services: ServicesDep,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> Response:
    op_id = parse_idempotency_key(idempotency_key)
    op = operation_key("delete_day_session", day_id)

    def work(session: Any) -> None:
        if _already_processed(session, user.id, op_id, op):
            return
        transcripts.delete_day_session(session, user.id, day_id)
        if op_id is not None:
            record_processed(session, user.id, op_id, 204, op)

    await _run(services, work)
    return Response(status_code=204)


# --- split and merge -----------------------------------------------------------------------


@router.post("/conversations/{conversation_id}/split", status_code=201)
async def split(
    conversation_id: uuid.UUID,
    body: SplitBody,
    user: CurrentUserDep,
    services: ServicesDep,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    op_id = parse_idempotency_key(idempotency_key)
    new_id = body.new_conversation_id or (
        uuid.uuid5(SPLIT_NAMESPACE, f"{user.id}:{op_id}") if op_id else uuid.uuid4()
    )
    op = operation_key("split_conversation", conversation_id, body.at_message_id, new_id)

    def work(session: Any) -> dict[str, Any] | None:
        if _already_processed(session, user.id, op_id, op):
            parent = transcripts._conversation_out(session, user.id, conversation_id)
            child = transcripts._conversation_out(session, user.id, new_id)
            if parent is None or child is None:
                raise not_found()
            return {"conversation": parent, "new_conversation": child, "repeated": True}
        result = transcripts.split_conversation(
            session, user.id, conversation_id, body.at_message_id, new_id, body.title
        )
        if op_id is not None:
            record_processed(session, user.id, op_id, 201, op)
        return {
            "conversation": result.conversation,
            "new_conversation": result.new_conversation,
            "moved_messages": result.moved_messages,
        }

    result: dict[str, Any] = await _run(services, work)
    if result.pop("repeated", False):
        response.status_code = 200
    return result


@router.post("/conversations/{conversation_id}/merge")
async def merge(
    conversation_id: uuid.UUID,
    body: MergeBody,
    user: CurrentUserDep,
    services: ServicesDep,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    op_id = parse_idempotency_key(idempotency_key)
    op = operation_key("merge_conversations", conversation_id, body.other_conversation_id)

    def work(session: Any) -> dict[str, Any]:
        if _already_processed(session, user.id, op_id, op):
            for candidate in (conversation_id, body.other_conversation_id):
                row = transcripts._conversation_out(session, user.id, candidate)
                if row is not None:
                    return {"conversation": row, "repeated": True}
            raise not_found()
        result = transcripts.merge_conversations(
            session, user.id, conversation_id, body.other_conversation_id
        )
        if op_id is not None:
            record_processed(session, user.id, op_id, 200, op)
        return {
            "conversation": result.conversation,
            "merged_conversation_id": result.merged_conversation_id,
            "other_title": result.other_title,
        }

    result: dict[str, Any] = await _run(services, work)
    result.pop("repeated", None)
    return result


# --- export, search, sync ------------------------------------------------------------------


@router.get("/conversations/{conversation_id}/export")
async def export(
    conversation_id: uuid.UUID,
    user: CurrentUserDep,
    services: ServicesDep,
    include_original: bool = False,
) -> Response:
    filename, body = await _run(
        services,
        lambda s: transcripts.export_conversation(s, user.id, conversation_id, include_original),
    )
    return Response(
        content=body.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/search")
async def search(
    user: CurrentUserDep,
    services: ServicesDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    date_from: Annotated[dt.date | None, Query(alias="from")] = None,
    date_to: Annotated[dt.date | None, Query(alias="to")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1)] = None,
) -> dict[str, Any]:
    if date_from and date_to and date_to < date_from:
        raise ApiError(400, "invalid_range", "'to' must not be before 'from'")
    page = min(limit or services.settings.search_page_limit, services.settings.search_page_limit)
    result: dict[str, Any] = await _run(
        services,
        lambda s: transcripts.search_messages(s, user.id, q, date_from, date_to, page, cursor),
    )
    return result


@router.get("/sync/changes")
async def sync_changes(
    user: CurrentUserDep,
    services: ServicesDep,
    cursor: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int | None, Query(ge=1)] = None,
) -> dict[str, Any]:
    page = min(limit or services.settings.sync_page_limit, services.settings.sync_page_limit)
    result: dict[str, Any] = await _run(
        services, lambda s: transcripts.sync_changes(s, user.id, cursor, page)
    )
    return result


# --- day sessions (Full-Day, T6.1) ----------------------------------------------------------


class CreateDay(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    local_date: dt.date
    timezone: str = Field(min_length=1, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("timezone must be an IANA time zone name") from exc
        return value


@router.post("/day-sessions", status_code=201)
async def create_day(
    body: CreateDay,
    user: CurrentUserDep,
    services: ServicesDep,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    op_id = parse_idempotency_key(idempotency_key)
    day_id = body.id or (uuid.uuid5(DAY_NAMESPACE, f"{user.id}:{op_id}") if op_id else uuid.uuid4())
    now = services.clock.now()
    row, created = await _run(
        services,
        lambda s: days.create_day(s, user.id, day_id, body.local_date, body.timezone, now),
    )
    if not created:
        response.status_code = 200
    result: dict[str, Any] = row
    return result


@router.get("/day-sessions/{day_id}")
async def get_day(day_id: uuid.UUID, user: CurrentUserDep, services: ServicesDep) -> dict[str, Any]:
    result: dict[str, Any] = await _run(services, lambda s: days.day_detail(s, user.id, day_id))
    return result


@router.post("/day-sessions/{day_id}/pause")
async def pause_day(
    day_id: uuid.UUID, user: CurrentUserDep, services: ServicesDep
) -> dict[str, Any]:
    result: dict[str, Any] = await _run(services, lambda s: days.pause_day(s, user.id, day_id))
    return result


@router.post("/day-sessions/{day_id}/resume")
async def resume_day(
    day_id: uuid.UUID, user: CurrentUserDep, services: ServicesDep
) -> dict[str, Any]:
    result: dict[str, Any] = await _run(services, lambda s: days.resume_day(s, user.id, day_id))
    return result


@router.post("/day-sessions/{day_id}/end")
async def end_day(day_id: uuid.UUID, user: CurrentUserDep, services: ServicesDep) -> dict[str, Any]:
    now = services.clock.now()
    day, ended = await _run(services, lambda s: days.end_day(s, user.id, day_id, now))
    for stream_id in ended:
        await services.registry.discard(user.id, stream_id, CloseCode.STREAM_ENDED)
    result: dict[str, Any] = day
    return result


# --- account deletion ----------------------------------------------------------------------


@router.delete("/me")
async def delete_me(
    services: ServicesDep,
    authorization: Annotated[str | None, Header()] = None,
) -> Response:
    """Deletes all server data and the Firebase user. Retry-safe with the same token."""
    if services.directory is None:
        raise ApiError(503, "deletion_unavailable", "Account deletion is not available")
    principal = await verify_principal(services, authorization, check_revoked=True)
    deleted = await _run(services, lambda s: account.delete_server_data(s, principal.subject))
    if deleted.user_id is not None:
        for stream_id in deleted.live_stream_ids:
            await services.registry.discard(deleted.user_id, stream_id, CloseCode.STREAM_ENDED)
    directory = services.directory
    try:
        await run_in_threadpool(directory.delete_user, principal.subject)
    except VerifierUnavailable as exc:
        # Server data is already deleted; the sign-in account remains until a retry succeeds.
        raise ApiError(
            503,
            "account_deletion_incomplete",
            "Your data was deleted, but the sign-in account could not be removed yet",
            detail="Try again to finish deleting the account.",
        ) from exc
    await _run(services, lambda s: account.mark_auth_user_deleted(s, principal.subject))
    return Response(status_code=204)


__all__ = ["auth_unavailable", "router"]
