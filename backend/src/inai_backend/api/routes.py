"""REST endpoints for the Specific Conversation slice.

All routes require a verified Firebase ID token (``Authorization: Bearer``). Identity comes only
from the verified principal; request bodies never carry a user id.
"""

import datetime as dt
import uuid
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Header, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from inai_backend import consents
from inai_backend import conversations as conv
from inai_backend.api.deps import CurrentUserDep, ServicesDep, parse_idempotency_key
from inai_backend.errors import ApiError, not_found
from inai_backend.streaming import service
from inai_backend.streaming.protocol import CloseCode

router = APIRouter(prefix="/v1")

MAX_HISTORY_DAYS = 92
IDEMPOTENCY_NAMESPACE = uuid.UUID("0b8f7c3e-6c1d-4b8e-9d55-6c9f3f1f2a10")


def _valid_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("timezone must be an IANA time zone name") from exc
    return value


@router.get("/me")
async def get_me(user: CurrentUserDep, services: ServicesDep) -> dict[str, Any]:
    row = await run_in_threadpool(
        services.db.run,
        lambda s: s.execute(
            text("SELECT id, timezone, created_at FROM users WHERE id = :u"), {"u": user.id}
        ).one(),
    )
    required = services.settings.required_notices
    consent = await run_in_threadpool(
        services.db.run, lambda s: consents.status(s, user.id, required)
    )
    return {
        "id": row.id,
        "timezone": row.timezone,
        "created_at": row.created_at,
        "consents": consent,
    }


class ConsentItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=1, max_length=64)
    notice_version: str = Field(min_length=1, max_length=64)
    locale: str | None = Field(default=None, max_length=35)


class RecordConsents(BaseModel):
    model_config = ConfigDict(extra="forbid")

    consents: list[ConsentItem] = Field(min_length=1, max_length=10)


@router.post("/consents")
async def record_consents(
    body: RecordConsents, user: CurrentUserDep, services: ServicesDep
) -> dict[str, Any]:
    """Records acknowledgement of the current notice versions (idempotent). Returns the same
    consent state as ``GET /v1/me``."""
    required = services.settings.required_notices
    items = [(c.type, c.notice_version, c.locale) for c in body.consents]
    now = services.clock.now()

    def work(session: Any) -> dict[str, Any]:
        consents.record(session, user.id, required, items, now)
        return consents.status(session, user.id, required)

    try:
        return await run_in_threadpool(services.db.run, work)
    except consents.UnknownNotice as exc:
        raise ApiError(
            409,
            "notice_outdated",
            "This notice has changed",
            detail="Please read the current notice and accept it again.",
        ) from exc


@router.get("/languages")
async def list_languages(_: CurrentUserDep, services: ServicesDep) -> dict[str, Any]:
    entries = services.catalog.verified()
    return {
        "languages": [
            {
                "code": e.app_code,
                "display_name_native": e.display_name_native,
                "display_name_en": e.display_name_en,
                "status": e.status.value,
                "limitations": e.limitations or None,
            }
            for e in entries
        ],
        # FR-02: with no verified language, recording is disabled with an honest explanation.
        "recording_available": bool(entries),
        "audio_formats": list(services.audio_formats) if entries else [],
    }


class CreateConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    local_date: dt.date
    timezone: str = Field(min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=200)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str) -> str:
        return _valid_timezone(value)


@router.post("/conversations", status_code=201)
async def create_conversation(
    body: CreateConversation,
    user: CurrentUserDep,
    services: ServicesDep,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    op_id = parse_idempotency_key(idempotency_key)
    conversation_id = body.id
    if conversation_id is None:
        # Deterministic id per (user, Idempotency-Key): a retried create resolves to the same row.
        conversation_id = (
            uuid.uuid5(IDEMPOTENCY_NAMESPACE, f"{user.id}:{op_id}") if op_id else uuid.uuid4()
        )
    new = conv.NewConversation(conversation_id, body.local_date, body.timezone, body.title)
    now = services.clock.now()
    op = conv.operation_key("create_conversation", conversation_id)

    def work(session: Any) -> tuple[dict[str, Any], bool]:
        if op_id is not None:
            # Refuses a key that was used for a different operation; a retry of this create is
            # answered by the deterministic id below (created=False, 200).
            conv.check_processed(session, user.id, op_id, op)
        row, created = conv.create_specific_conversation(session, user.id, new, now)
        if op_id is not None:
            conv.record_processed(session, user.id, op_id, 201, op)
        return row, created

    row, created = await run_in_threadpool(services.db.run, work)
    if not created:
        response.status_code = 200
    return row


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: uuid.UUID,
    user: CurrentUserDep,
    services: ServicesDep,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1)] = None,
) -> dict[str, Any]:
    page = min(limit or services.settings.message_page_limit, services.settings.message_page_limit)
    return await run_in_threadpool(
        services.db.run,
        lambda s: conv.conversation_detail(s, user.id, conversation_id, limit=page, cursor=cursor),
    )


@router.get("/day-sessions")
async def list_days(
    user: CurrentUserDep,
    services: ServicesDep,
    date_from: Annotated[dt.date, Query(alias="from")],
    date_to: Annotated[dt.date, Query(alias="to")],
) -> dict[str, Any]:
    if date_to < date_from:
        raise ApiError(400, "invalid_range", "'to' must not be before 'from'")
    if (date_to - date_from).days > MAX_HISTORY_DAYS:
        raise ApiError(400, "range_too_large", f"At most {MAX_HISTORY_DAYS} days per request")
    days = await run_in_threadpool(
        services.db.run, lambda s: conv.day_history(s, user.id, date_from, date_to)
    )
    return {"days": days}


@router.get("/streams/active")
async def get_active_stream(user: CurrentUserDep, services: ServicesDep) -> dict[str, Any]:
    info = await run_in_threadpool(services.db.run, lambda s: service.active_stream(s, user.id))
    return {"stream": info}


@router.post("/streams/{client_stream_id}/end")
async def end_paused_stream(
    client_stream_id: uuid.UUID,
    user: CurrentUserDep,
    services: ServicesDep,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Owner ends their *paused* stream from any authenticated session (A11). A live or
    reconnecting stream is never ended this way."""
    op_id = parse_idempotency_key(idempotency_key)
    now = services.clock.now()
    op = conv.operation_key("end_paused_stream", client_stream_id)

    def work(session: Any) -> tuple[service.RemoteEndOutcome, uuid.UUID | None]:
        if op_id is not None:
            conv.check_processed(session, user.id, op_id, op)
        outcome, conversation_id = service.end_paused_remotely(
            session, user.id, client_stream_id, now
        )
        if op_id is not None and outcome is not service.RemoteEndOutcome.NOT_FOUND:
            conv.record_processed(session, user.id, op_id, 200, op)
        return outcome, conversation_id

    outcome, conversation_id = await run_in_threadpool(services.db.run, work)
    if outcome is service.RemoteEndOutcome.NOT_FOUND:
        raise not_found()
    if outcome is service.RemoteEndOutcome.NOT_PAUSED:
        raise ApiError(
            409,
            "stream_not_paused",
            "That recording is no longer paused",
            detail="Only a paused recording can be ended here.",
        )
    if outcome is service.RemoteEndOutcome.ENDED:
        # Tell the original device, if it is connected to this instance; otherwise its next
        # resume attempt receives stream_ended from the checkpoint state.
        await services.registry.discard(user.id, client_stream_id, CloseCode.STREAM_ENDED)
    return {
        "outcome": outcome.value,
        "conversation_id": str(conversation_id) if conversation_id else None,
    }
