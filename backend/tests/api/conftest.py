"""Application-level test harness (REST + WebSocket) on a fresh PostgreSQL schema per test."""

import dataclasses
import datetime as dt
import os
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

from inai_backend.app import create_app
from inai_backend.asr.fake import FakeAsrConfig, FakeAsrProvider
from inai_backend.clock import ManualClock
from inai_backend.config import Settings
from inai_backend.db.session import Database
from inai_backend.languages.catalog import LanguageCatalog, LanguageEntry, LanguageStatus
from tests.api.support import START, FakeDirectory, FakeVerifier, Harness
from tests.db.support import alembic_config, quoted


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("INAI_TEST_DATABASE_URL")
    if not url:
        if os.environ.get("INAI_REQUIRE_DB") == "1":
            pytest.fail("INAI_REQUIRE_DB=1 but INAI_TEST_DATABASE_URL is not set")
        pytest.skip("INAI_TEST_DATABASE_URL not set; application tests need PostgreSQL")
    return url


@pytest.fixture
def schema(database_url: str) -> Iterator[str]:
    name = f"api_{uuid.uuid4().hex}"
    admin = create_engine(database_url)
    try:
        with admin.connect() as conn:
            conn.execute(text(f"CREATE SCHEMA {quoted(name)}"))
            conn.execute(text(f"SET search_path TO {quoted(name)}"))
            conn.commit()
            command.upgrade(alembic_config(conn), "head")
            conn.commit()
        yield name
    finally:
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {quoted(name)} CASCADE"))
            conn.commit()
        admin.dispose()


@pytest.fixture
def app_engine(database_url: str, schema: str) -> Iterator[Engine]:
    eng = create_engine(database_url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        yield eng
    finally:
        eng.dispose()


# Test-only catalog entry for the fake provider. The shipped catalog is empty (no language is
# verified for any real provider); this entry exists only inside the tests.
TEST_LANGUAGE = LanguageEntry(
    app_code="en",
    display_name_native="English",
    display_name_en="English",
    provider_id="fake",
    provider_locale="fake-en",
    status=LanguageStatus.VERIFIED_STREAMING,
    evidence_ref="tests-only:fake-provider",
    verified_at=dt.date(2026, 11, 26),
)


@pytest.fixture
def asr_config() -> FakeAsrConfig:
    return FakeAsrConfig(chunks_per_final=3)


@pytest.fixture
def required_notices() -> tuple[tuple[str, str], ...]:
    """Notices required before recording. Empty here; test_consents.py overrides it."""
    return ()


@pytest.fixture
def settings_overrides() -> dict[str, Any]:
    """Settings fields to replace for one test module (for example tighter stream limits)."""
    return {}


@pytest.fixture
def harness(
    app_engine: Engine,
    database_url: str,
    asr_config: FakeAsrConfig,
    required_notices: tuple[tuple[str, str], ...],
    settings_overrides: dict[str, Any],
) -> Iterator[Harness]:
    settings = Settings(
        database_url=database_url,
        asr_provider="fake",
        reconnect_grace_s=30.0,
        ws_auth_timeout_s=0.5,
        max_chunk_bytes=4096,
        message_page_limit=50,
        required_notices=required_notices,
    )
    settings = dataclasses.replace(settings, **settings_overrides)
    clock = ManualClock(START)
    verifier = FakeVerifier(clock)
    directory = FakeDirectory(verifier)
    app = create_app(
        settings,
        db=Database(app_engine),
        verifier=verifier,
        provider=FakeAsrProvider(asr_config),
        clock=clock,
        catalog=LanguageCatalog([TEST_LANGUAGE], "fake", None),
        directory=directory,
        run_sweeper=False,
    )
    with TestClient(app) as client:
        yield Harness(
            client=client,
            clock=clock,
            engine=app_engine,
            app=app,
            asr=asr_config,
            verifier=verifier,
            directory=directory,
        )
