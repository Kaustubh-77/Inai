"""Request dependencies: application services and the authenticated user."""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Request
from starlette.concurrency import run_in_threadpool

from inai_backend.auth.users import AccountDeleted, CurrentUser, provision_user
from inai_backend.auth.verifier import (
    AccountDirectory,
    InvalidToken,
    TokenVerifier,
    VerifiedPrincipal,
    VerifierUnavailable,
)
from inai_backend.clock import Clock
from inai_backend.config import Settings
from inai_backend.db.session import Database
from inai_backend.errors import ApiError, unauthenticated
from inai_backend.languages.catalog import LanguageCatalog
from inai_backend.streaming.limits import StreamLimiter
from inai_backend.streaming.registry import StreamRegistry


@dataclass
class Services:
    settings: Settings
    db: Database
    verifier: TokenVerifier
    clock: Clock
    catalog: LanguageCatalog
    registry: StreamRegistry
    # WebSocket connection and event limits, shared by every connection in this process.
    limits: StreamLimiter
    # Audio formats accepted by the active ASR adapter; clients must pick one, never assume.
    audio_formats: tuple[str, ...] = ()
    # Identity-provider account operations (account deletion). None: deletion unavailable.
    directory: AccountDirectory | None = None


def get_services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


ServicesDep = Annotated[Services, Depends(get_services)]


def _bearer(authorization: str | None) -> str:
    if not authorization:
        raise unauthenticated()
    scheme, _, credential = authorization.partition(" ")
    if scheme.lower() != "bearer" or not credential.strip():
        raise unauthenticated()
    return credential.strip()


def auth_unavailable() -> ApiError:
    return ApiError(503, "auth_unavailable", "Sign-in could not be checked. Please try again.")


def account_deleted() -> ApiError:
    return ApiError(401, "account_deleted", "This account has been deleted")


async def verify_principal(
    services: Services, authorization: str | None, *, check_revoked: bool = False
) -> VerifiedPrincipal:
    credential = _bearer(authorization)
    try:
        return await run_in_threadpool(
            lambda: services.verifier.verify(credential, check_revoked=check_revoked)
        )
    except InvalidToken as exc:
        raise unauthenticated() from exc
    except VerifierUnavailable as exc:
        raise auth_unavailable() from exc


async def get_current_user(
    services: ServicesDep,
    authorization: Annotated[str | None, Header()] = None,
) -> CurrentUser:
    principal = await verify_principal(services, authorization)
    try:
        return await run_in_threadpool(
            services.db.run, lambda s: provision_user(s, principal.subject)
        )
    except AccountDeleted as exc:
        raise account_deleted() from exc


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def parse_idempotency_key(value: str | None) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ApiError(400, "invalid_idempotency_key", "Idempotency-Key must be a UUID") from exc
