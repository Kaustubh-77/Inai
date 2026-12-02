"""Test-only backend for native transport end-to-end tests (Prompt 8).

Runs the real FastAPI app (REST + WebSocket) on 127.0.0.1 (by default) with:
- a fresh PostgreSQL schema migrated to head (dropped on exit),
- a token-verifier TEST DOUBLE (``good:<subject>`` tokens, valid one hour; anything else fails),
- the fake ASR provider (no audio leaves the machine; text is clearly marked as fake),
- a test-only verified catalog entry for ``en`` on the fake provider.

``--provider sherpa`` swaps in the local open-source recogniser (real English recognition on this
machine's CPU; no audio leaves the process, no key, no paid service). It needs the optional
``sherpa`` extra and ``INAI_SHERPA_MODEL_DIR`` pointing at the checksum-verified model. The fake
provider stays the default, so CI and the existing demo are unchanged.

``--reuse-schema e2e_<32 hex>`` attaches to a schema that another instance of this server created
(so two local test servers, for example fake and sherpa, share one data set). The schema must
already exist and be migrated to head; it is only read-checked, never migrated, and never dropped
on exit. Without the option the server behaves as before.

This file lives under ``tests/`` and is never part of the shipped package: production uses the
Firebase verifier only. It binds to loopback by default. ``--host 0.0.0.0`` is only for running
inside a local container whose published port is bound to the host's loopback
(``-p 127.0.0.1:PORT:PORT``); never expose it further.

Usage: INAI_TEST_DATABASE_URL=... python -m tests.e2e.fake_stream_server --port 8765 --grace 3
"""

import argparse
import datetime as dt
import os
import re
import sys
import uuid
from dataclasses import dataclass

import uvicorn
from alembic import command
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from sqlalchemy import Connection, Engine, create_engine, text

from inai_backend.app import create_app
from inai_backend.asr import create_provider
from inai_backend.asr.base import AsrProvider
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
    # False for a reused schema: it belongs to another server instance and is never dropped.
    owns_schema: bool = True


# Only schemas created by this server can be reused: "e2e_" followed by a uuid4 hex string.
_REUSABLE_SCHEMA = re.compile(r"e2e_[0-9a-f]{32}")


class SchemaReuseError(RuntimeError):
    """The schema named by --reuse-schema cannot be used safely."""


def validate_reuse_name(name: str) -> str:
    if not _REUSABLE_SCHEMA.fullmatch(name):
        raise SchemaReuseError(
            "--reuse-schema must name a schema created by this server (e2e_ + 32 hex characters)"
        )
    return name


def verify_reusable(conn: Connection, schema: str) -> None:
    """Read-only checks (SELECT only): the schema exists and is already migrated to head.
    A reused schema is never migrated: a mismatch is refused, not repaired."""
    exists = conn.execute(
        text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :s"), {"s": schema}
    ).first()
    if exists is None:
        raise SchemaReuseError(f"schema {schema} does not exist")
    versioned = conn.execute(
        text(
            "SELECT 1 FROM information_schema.tables"
            " WHERE table_schema = :s AND table_name = 'alembic_version'"
        ),
        {"s": schema},
    ).first()
    if versioned is None:
        raise SchemaReuseError(f"schema {schema} has no migration history")
    current = list(
        conn.execute(
            text(f"SELECT version_num FROM {quoted(schema)}.alembic_version")  # noqa: S608
        ).scalars()
    )
    head = ScriptDirectory.from_config(alembic_config(conn)).get_current_head()
    if current != [head]:
        raise SchemaReuseError(f"schema {schema} is at {current}, not at head {head}")


PROVIDERS = ("fake", "sherpa")


def fake_catalog() -> LanguageCatalog:
    return LanguageCatalog(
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


def sherpa_catalog() -> LanguageCatalog:
    """Test-only entry for the local open-source model, labelled as an unvalidated evaluation."""
    label = "English (open-source test model)"
    return LanguageCatalog(
        [
            LanguageEntry(
                app_code="en",
                display_name_native=label,
                display_name_en=label,
                provider_id="sherpa",
                provider_locale="en",
                status=LanguageStatus.VERIFIED_LIMITED,
                evidence_ref="tests-only:sherpa-onnx-streaming-zipformer-en-2023-06-26",
                verified_at=dt.date(2026, 12, 1),
                limitations=(
                    "Evaluation only. Open-source model trained on read US English; accuracy on"
                    " Indian English and conversation is not validated. Some everyday words,"
                    ' including "hello" and "today", and product names such as Inai may be'
                    " misspelled. Runs on this server; no audio is sent to any other service."
                ),
            )
        ],
        "sherpa",
        None,
    )


def provider_and_catalog(name: str) -> tuple[AsrProvider, LanguageCatalog]:
    if name == "fake":
        return FakeAsrProvider(FakeAsrConfig(chunks_per_final=3)), fake_catalog()
    if name == "sherpa":
        return create_provider("sherpa"), sherpa_catalog()
    raise ValueError(f"unknown provider {name!r}")


def build(
    url: str,
    grace: float,
    *,
    require_consent: bool = False,
    provider_name: str = "fake",
    reuse_schema: str | None = None,
) -> tuple[FastAPI, Resources]:
    # Validate the reuse name and load (and checksum-verify) the provider before touching the
    # database.
    if reuse_schema is not None:
        validate_reuse_name(reuse_schema)
    provider, catalog = provider_and_catalog(provider_name)
    admin = create_engine(url)
    if reuse_schema is None:
        schema = f"e2e_{uuid.uuid4().hex}"
        owns_schema = True
        with admin.connect() as conn:
            conn.execute(text(f"CREATE SCHEMA {quoted(schema)}"))
            conn.execute(text(f"SET search_path TO {quoted(schema)}"))
            conn.commit()
            command.upgrade(alembic_config(conn), "head")
            conn.commit()
    else:
        schema = reuse_schema
        owns_schema = False
        try:
            with admin.connect() as conn:
                verify_reusable(conn, schema)
                conn.rollback()
        except Exception:
            admin.dispose()
            raise
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    settings = Settings(
        database_url=url,
        asr_provider=provider_name,
        reconnect_grace_s=grace,
        ws_auth_timeout_s=5.0,
        expiry_sweep_interval_s=0.5,
        required_notices=E2E_NOTICES if require_consent else (),
    )
    app = create_app(
        settings,
        db=Database(engine),
        verifier=LoopbackTestVerifier(),
        provider=provider,
        catalog=catalog,
        directory=LoopbackAccountDirectory(),
        run_sweeper=True,
    )
    return app, Resources(admin, engine, schema, owns_schema)


def cleanup(resources: Resources) -> None:
    resources.engine.dispose()
    if resources.owns_schema:
        with resources.admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {quoted(resources.schema)} CASCADE"))
            conn.commit()
    resources.admin.dispose()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="bind address; 0.0.0.0 only inside a container published on host loopback",
    )
    parser.add_argument("--grace", type=float, default=3.0, help="reconnect grace window (s)")
    parser.add_argument(
        "--require-consent",
        action="store_true",
        help="require the E2E_NOTICES before a new stream (as production requires notices)",
    )
    parser.add_argument(
        "--provider",
        choices=PROVIDERS,
        default="fake",
        help="ASR provider: fake (default) or sherpa (local open-source model)",
    )
    parser.add_argument(
        "--reuse-schema",
        metavar="SCHEMA",
        default=None,
        help="attach to an existing e2e_ schema at head (never migrated, never dropped)",
    )
    args = parser.parse_args()
    url = os.environ.get("INAI_TEST_DATABASE_URL")
    if not url:
        print("INAI_TEST_DATABASE_URL is required", file=sys.stderr)
        return 2
    try:
        app, resources = build(
            url,
            args.grace,
            require_consent=args.require_consent,
            provider_name=args.provider,
            reuse_schema=args.reuse_schema,
        )
    except SchemaReuseError as exc:
        print(f"cannot reuse schema: {exc}", file=sys.stderr)
        return 2
    try:
        # The schema name lets a CI step inspect the test data (synthetic only) afterwards.
        print(f"SCHEMA {resources.schema}", flush=True)
        print(f"READY {args.port}", flush=True)
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        cleanup(resources)
    return 0


if __name__ == "__main__":
    sys.exit(main())
