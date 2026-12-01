"""Test-only backend for native transport end-to-end tests (Prompt 8).

Runs the real FastAPI app (REST + WebSocket) on 127.0.0.1 with:
- a fresh PostgreSQL schema migrated to head (dropped on exit),
- a token-verifier TEST DOUBLE (``good:<subject>`` tokens, valid one hour; anything else fails),
- the fake ASR provider (no audio leaves the machine; text is clearly marked as fake),
- a test-only verified catalog entry for ``en`` on the fake provider.

This file lives under ``tests/`` and is never part of the shipped package: production uses the
Firebase verifier only. It binds to loopback only.

Usage: INAI_TEST_DATABASE_URL=... python -m tests.e2e.fake_stream_server --port 8765 --grace 3
"""

import argparse
import datetime as dt
import os
import sys
import uuid
from dataclasses import dataclass

import uvicorn
from alembic import command
from fastapi import FastAPI
from sqlalchemy import Engine, create_engine, text

from inai_backend.app import create_app
from inai_backend.asr.fake import FakeAsrConfig, FakeAsrProvider
from inai_backend.auth.verifier import InvalidToken, VerifiedPrincipal
from inai_backend.config import Settings
from inai_backend.db.session import Database
from inai_backend.languages.catalog import LanguageCatalog, LanguageEntry, LanguageStatus
from tests.db.support import alembic_config, quoted


class LoopbackTestVerifier:
    """Accepts ``good:<subject>`` (one hour) and ``short:<subject>:<seconds>``. Test double only."""

    def verify(self, id_token: str, *, check_revoked: bool = False) -> VerifiedPrincipal:
        now = dt.datetime.now(dt.UTC)
        parts = id_token.split(":")
        if parts[0] == "good" and len(parts) == 2 and parts[1]:
            return VerifiedPrincipal(parts[1], now + dt.timedelta(hours=1))
        if parts[0] == "short" and len(parts) == 3 and parts[1]:
            return VerifiedPrincipal(parts[1], now + dt.timedelta(seconds=float(parts[2])))
        raise InvalidToken("invalid")


class LoopbackAccountDirectory:
    """Test double for the identity-provider account directory: deleting a user always succeeds
    (there is no real identity provider behind the loopback verifier)."""

    def __init__(self) -> None:
        self.deleted: list[str] = []

    def delete_user(self, subject: str) -> None:
        self.deleted.append(subject)


# Notice versions the on-device end-to-end test must acknowledge (--require-consent).
E2E_NOTICES = (("privacy_notice", "e2e-1"), ("recording_responsibility", "e2e-1"))


@dataclass
class Resources:
    admin: Engine
    engine: Engine
    schema: str


def build(url: str, grace: float, *, require_consent: bool = False) -> tuple[FastAPI, Resources]:
    schema = f"e2e_{uuid.uuid4().hex}"
    admin = create_engine(url)
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {quoted(schema)}"))
        conn.execute(text(f"SET search_path TO {quoted(schema)}"))
        conn.commit()
        command.upgrade(alembic_config(conn), "head")
        conn.commit()
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    settings = Settings(
        database_url=url,
        asr_provider="fake",
        reconnect_grace_s=grace,
        ws_auth_timeout_s=5.0,
        expiry_sweep_interval_s=0.5,
        required_notices=E2E_NOTICES if require_consent else (),
    )
    catalog = LanguageCatalog(
        [
            LanguageEntry(
                app_code="en",
                display_name_native="English",
                display_name_en="English",
                provider_id="fake",
                provider_locale="fake-en",
                status=LanguageStatus.VERIFIED_STREAMING,
                evidence_ref="tests-only:fake-provider",
                verified_at=dt.date(2026, 11, 26),
            )
        ],
        "fake",
        None,
    )
    app = create_app(
        settings,
        db=Database(engine),
        verifier=LoopbackTestVerifier(),
        provider=FakeAsrProvider(FakeAsrConfig(chunks_per_final=3)),
        catalog=catalog,
        directory=LoopbackAccountDirectory(),
        run_sweeper=True,
    )
    return app, Resources(admin, engine, schema)


def cleanup(resources: Resources) -> None:
    resources.engine.dispose()
    with resources.admin.connect() as conn:
        conn.execute(text(f"DROP SCHEMA {quoted(resources.schema)} CASCADE"))
        conn.commit()
    resources.admin.dispose()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--grace", type=float, default=3.0, help="reconnect grace window (s)")
    parser.add_argument(
        "--require-consent",
        action="store_true",
        help="require the E2E_NOTICES before a new stream (as production requires notices)",
    )
    args = parser.parse_args()
    url = os.environ.get("INAI_TEST_DATABASE_URL")
    if not url:
        print("INAI_TEST_DATABASE_URL is required", file=sys.stderr)
        return 2
    app, resources = build(url, args.grace, require_consent=args.require_consent)
    try:
        # The schema name lets a CI step inspect the test data (synthetic only) afterwards.
        print(f"SCHEMA {resources.schema}", flush=True)
        print(f"READY {args.port}", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    finally:
        cleanup(resources)
    return 0


if __name__ == "__main__":
    sys.exit(main())
