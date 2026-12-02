"""``--reuse-schema`` against PostgreSQL: a second server attaches to an existing schema at
head, sees its data, and leaves it in place on exit; a missing or unmigrated schema is refused
without creating or migrating anything. Skipped without INAI_TEST_DATABASE_URL (fails in CI if
INAI_REQUIRE_DB=1, like the other schema tests)."""

import os
import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from sqlalchemy import Engine, text

from tests.db.support import alembic_config, quoted
from tests.e2e.fake_stream_server import SchemaReuseError, build, cleanup


def _exists(engine: Engine, schema: str) -> bool:
    with engine.connect() as conn:
        return (
            conn.execute(
                text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :s"),
                {"s": schema},
            ).first()
            is not None
        )


@pytest.fixture
def schemas(engine: Engine) -> Iterator[list[str]]:
    """Schemas created by a test; all are dropped afterwards, whatever the test did."""
    created: list[str] = []
    try:
        yield created
    finally:
        with engine.connect() as conn:
            for schema in created:
                conn.execute(text(f"DROP SCHEMA IF EXISTS {quoted(schema)} CASCADE"))
            conn.commit()


def _url() -> str:
    url = os.environ.get("INAI_TEST_DATABASE_URL")
    assert url
    return url


def test_reused_schema_keeps_its_data_and_is_not_dropped(
    engine: Engine, schemas: list[str]
) -> None:
    schema = f"e2e_{uuid.uuid4().hex}"
    schemas.append(schema)
    with engine.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {quoted(schema)}"))
        conn.execute(text(f"SET search_path TO {quoted(schema)}"))
        conn.commit()
        command.upgrade(alembic_config(conn), "head")
        conn.execute(text("INSERT INTO users (auth_subject) VALUES ('reuse-check')"))
        conn.commit()

    _app, resources = build(_url(), 1.0, reuse_schema=schema)
    assert resources.schema == schema and not resources.owns_schema
    with resources.engine.connect() as conn:  # the app's engine uses the reused schema
        subjects = conn.execute(text("SELECT auth_subject FROM users")).scalars().all()
    assert subjects == ["reuse-check"]
    cleanup(resources)

    assert _exists(engine, schema)
    with engine.connect() as conn:
        count = conn.execute(
            text(f"SELECT count(*) FROM {quoted(schema)}.users")  # noqa: S608 (generated name)
        ).scalar_one()
    assert count == 1


def test_missing_schema_is_refused_and_not_created(engine: Engine, schemas: list[str]) -> None:
    schema = f"e2e_{uuid.uuid4().hex}"
    schemas.append(schema)
    with pytest.raises(SchemaReuseError):
        build(_url(), 1.0, reuse_schema=schema)
    assert not _exists(engine, schema)


def test_unmigrated_schema_is_refused_and_not_migrated(engine: Engine, schemas: list[str]) -> None:
    schema = f"e2e_{uuid.uuid4().hex}"
    schemas.append(schema)
    with engine.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {quoted(schema)}"))
        conn.commit()
    with pytest.raises(SchemaReuseError):
        build(_url(), 1.0, reuse_schema=schema)
    with engine.connect() as conn:
        tables = conn.execute(
            text("SELECT count(*) FROM information_schema.tables WHERE table_schema = :s"),
            {"s": schema},
        ).scalar_one()
    assert tables == 0  # nothing was migrated into it


def test_default_build_still_creates_and_drops_its_own_schema(engine: Engine) -> None:
    _app, resources = build(_url(), 1.0)
    assert resources.owns_schema and _exists(engine, resources.schema)
    cleanup(resources)
    assert not _exists(engine, resources.schema)
