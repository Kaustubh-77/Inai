"""FastAPI application factory.

``create_app`` takes its collaborators explicitly so tests can inject a token-verifier double, a
manual clock and a configured fake ASR provider. ``create_app_from_env`` wires production:
Firebase verification is mandatory there; there is no authentication bypass.
"""

import asyncio
import contextlib
import datetime as dt
import logging
import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from inai_backend import account, transcripts
from inai_backend.api.deps import Services
from inai_backend.api.routes import router
from inai_backend.api.tools import router as tools_router
from inai_backend.asr import create_provider
from inai_backend.asr.base import AsrProvider
from inai_backend.auth.verifier import (
    AccountDirectory,
    FirebaseAccountDirectory,
    FirebaseTokenVerifier,
    TokenVerifier,
)
from inai_backend.clock import Clock, SystemClock
from inai_backend.config import ConfigError, Settings
from inai_backend.db.session import Database, make_engine
from inai_backend.errors import install_error_handlers
from inai_backend.languages.catalog import LanguageCatalog
from inai_backend.log_redaction import install_log_redaction
from inai_backend.streaming import service
from inai_backend.streaming.handler import stream_endpoint
from inai_backend.streaming.limits import StreamLimiter
from inai_backend.streaming.protocol import CloseCode
from inai_backend.streaming.registry import StreamRegistry

log = logging.getLogger(__name__)


async def _expiry_sweeper(services: Services) -> None:
    """Background expiry of reconnect-pending streams whose grace window passed (A11).
    Start and resume also run the same check lazily. It also runs maintenance (tombstone and
    deleted-account guard pruning) every ``maintenance_interval_s``."""
    grace = services.settings.reconnect_grace_s
    last_maintenance = 0.0
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(services.settings.expiry_sweep_interval_s)
        try:
            ends = services.registry.last_audio_ends()
            now = services.clock.now()
            expired = await run_in_threadpool(
                services.db.run,
                lambda s, now=now, ends=ends: service.expire_due(s, now, grace, ends),
            )
            for user_id, stream_id in expired:
                await services.registry.discard(user_id, stream_id, CloseCode.STREAM_EXPIRED)
            if loop.time() - last_maintenance >= services.settings.maintenance_interval_s:
                last_maintenance = loop.time()
                await run_in_threadpool(
                    services.db.run, lambda s, now=now: _maintain(s, services, now)
                )
        except Exception as exc:
            log.error("expiry_sweep_failed type=%s", type(exc).__name__)


def _maintain(session: Any, services: Services, now: dt.datetime) -> None:
    settings = services.settings
    transcripts.prune_tombstones(session, now, dt.timedelta(days=settings.tombstone_retention_days))
    account.prune_deleted_account_guards(
        session, now, dt.timedelta(hours=settings.deleted_account_guard_hours)
    )


def create_app(
    settings: Settings,
    *,
    db: Database,
    verifier: TokenVerifier,
    provider: AsrProvider,
    clock: Clock | None = None,
    catalog: LanguageCatalog | None = None,
    directory: AccountDirectory | None = None,
    run_sweeper: bool = True,
) -> FastAPI:
    # Query strings (search terms) never reach this process's logs (audit S17).
    install_log_redaction()
    capabilities = provider.capabilities
    services = Services(
        settings=settings,
        db=db,
        verifier=verifier,
        clock=clock or SystemClock(),
        catalog=catalog
        or LanguageCatalog.load(
            settings.language_catalog_path, capabilities.provider_id, settings.asr_region
        ),
        registry=StreamRegistry(),
        limits=StreamLimiter(settings.stream_limits),
        audio_formats=tuple(capabilities.audio_formats),
        directory=directory,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        sweeper = asyncio.create_task(_expiry_sweeper(services)) if run_sweeper else None
        try:
            yield
        finally:
            if sweeper is not None:
                sweeper.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await sweeper
            await services.registry.shutdown()

    app = FastAPI(title="Inai backend", version="0.1.0", lifespan=lifespan)
    app.state.services = services
    app.state.provider = provider
    install_error_handlers(app)
    app.include_router(router)
    app.include_router(tools_router)
    app.add_api_websocket_route("/v1/stream", stream_endpoint)
    return app


def check_production_safety(settings: Settings, env: Mapping[str, str]) -> None:
    """Refuses development-only collaborators outside INAI_ENV=dev. With
    FIREBASE_AUTH_EMULATOR_HOST set, the Firebase Admin SDK accepts emulator tokens, so a leaked
    variable would let anyone sign in as anyone."""
    if settings.environment == "dev":
        return
    if env.get("FIREBASE_AUTH_EMULATOR_HOST", "").strip():
        raise ConfigError("FIREBASE_AUTH_EMULATOR_HOST is set; allowed only with INAI_ENV=dev")
    if settings.asr_provider == "fake":
        raise ConfigError("INAI_ASR_PROVIDER=fake is allowed only with INAI_ENV=dev")


def create_app_from_env() -> FastAPI:
    settings = Settings.from_env()
    if settings.firebase_project_id is None:
        raise ConfigError("INAI_FIREBASE_PROJECT_ID must be set")
    check_production_safety(settings, os.environ)
    return create_app(
        settings,
        db=Database(make_engine(settings.database_url)),
        verifier=FirebaseTokenVerifier(settings.firebase_project_id),
        provider=create_provider(settings.asr_provider),
        directory=FirebaseAccountDirectory(settings.firebase_project_id),
    )
