"""``--reuse-schema`` on the test server, without a database: name validation, read-only
verification (SELECT only, never a migration) and cleanup that never drops a reused schema.
The PostgreSQL-backed checks are in tests/db/test_reuse_schema_db.py."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

import pytest
from sqlalchemy import Connection, Engine

from tests.e2e.fake_stream_server import (
    Resources,
    SchemaReuseError,
    build,
    cleanup,
    validate_reuse_name,
    verify_reusable,
)

VALID = "e2e_0123456789abcdef0123456789abcdef"  # synthetic


@pytest.mark.parametrize(
    "name",
    [
        "",
        "e2e_",
        "e2e_0123456789abcdef0123456789abcde",  # 31 hex characters
        "e2e_0123456789abcdef0123456789abcdef0",  # 33
        "E2E_0123456789abcdef0123456789abcdef",
        "e2e_0123456789ABCDEF0123456789ABCDEF",  # upper-case hex
        "t12_0123456789abcdef0123456789abcdef",  # another fixture's prefix
        "public",
        VALID + "\n",
        " " + VALID,
        VALID + '"; DROP SCHEMA public CASCADE; --',
        "e2e_01234567-89ab-cdef-0123-456789abcdef",
    ],
)
def test_reuse_name_must_be_an_e2e_schema_created_by_this_server(name: str) -> None:
    with pytest.raises(SchemaReuseError):
        validate_reuse_name(name)


def test_valid_reuse_name_is_accepted() -> None:
    assert validate_reuse_name(VALID) == VALID


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalars(self) -> Iterator[Any]:
        return iter(self._rows)


class RecordingConnection:
    """Answers the three verification queries from ``answers`` and records every statement."""

    def __init__(self, exists: bool, versioned: bool, versions: list[str]) -> None:
        self.answers = [[1] if exists else [], [1] if versioned else [], versions]
        self.statements: list[str] = []

    def execute(self, statement: Any, params: Any = None) -> _Rows:
        self.statements.append(str(statement))
        return _Rows(self.answers[len(self.statements) - 1])


def _head() -> str:
    from alembic.script import ScriptDirectory

    from tests.db.support import alembic_config

    head = ScriptDirectory.from_config(alembic_config(cast(Connection, None))).get_current_head()
    assert head is not None
    return head


@pytest.mark.parametrize(
    ("exists", "versioned", "versions"),
    [
        (False, False, []),  # schema does not exist
        (True, False, []),  # no migration history
        (True, True, []),  # empty history
        (True, True, ["0001_initial_schema"]),  # behind head: refused, never migrated
        (True, True, ["unknown_revision"]),
    ],
)
def test_verification_refuses_missing_or_unmigrated_schemas(
    exists: bool, versioned: bool, versions: list[str]
) -> None:
    conn = RecordingConnection(exists, versioned, versions)
    with pytest.raises(SchemaReuseError):
        verify_reusable(cast(Connection, conn), VALID)
    assert all(s.lstrip().upper().startswith("SELECT") for s in conn.statements)


def test_verification_accepts_a_schema_at_head_using_select_only() -> None:
    conn = RecordingConnection(True, True, [_head()])
    verify_reusable(cast(Connection, conn), VALID)
    assert len(conn.statements) == 3
    assert all(s.lstrip().upper().startswith("SELECT") for s in conn.statements)
    assert f'"{VALID}".alembic_version' in conn.statements[2]


def test_invalid_reuse_name_is_refused_before_any_database_access() -> None:
    # The URL points nowhere: validation must fail before an engine is used.
    with pytest.raises(SchemaReuseError):
        build("postgresql+psycopg://nobody@127.0.0.1:1/none", 1.0, reuse_schema="public")


class RecordingEngine:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.disposed = False

    @contextmanager
    def connect(self) -> Iterator["RecordingEngine"]:
        yield self

    def execute(self, statement: Any, params: Any = None) -> None:
        self.statements.append(str(statement))

    def commit(self) -> None:
        pass

    def dispose(self) -> None:
        self.disposed = True


def test_cleanup_never_drops_a_reused_schema() -> None:
    admin, engine = RecordingEngine(), RecordingEngine()
    cleanup(Resources(cast(Engine, admin), cast(Engine, engine), VALID, owns_schema=False))
    assert admin.statements == []
    assert admin.disposed and engine.disposed


def test_cleanup_still_drops_a_schema_the_server_created() -> None:
    admin, engine = RecordingEngine(), RecordingEngine()
    cleanup(Resources(cast(Engine, admin), cast(Engine, engine), VALID))
    assert admin.statements == [f'DROP SCHEMA "{VALID}" CASCADE']
