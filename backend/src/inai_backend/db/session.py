"""Database engine and session handling (synchronous SQLAlchemy over psycopg 3).

Route handlers are synchronous and run in FastAPI's thread pool; the WebSocket path calls these
helpers through ``run_in_threadpool`` so the event loop is never blocked.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

T = TypeVar("T")


def make_engine(url: str, **kwargs: Any) -> Engine:
    # hide_parameters: database error messages (which end up in logs) must not contain statement
    # parameters, which include transcript text and identifiers.
    kwargs.setdefault("hide_parameters", True)
    return create_engine(url, pool_pre_ping=True, **kwargs)


class Database:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._factory = sessionmaker(engine, expire_on_commit=False)

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """One unit of work: commits on success, rolls back on any exception."""
        session = self._factory()
        try:
            with session.begin():
                yield session
        finally:
            session.close()

    def run(self, fn: Callable[[Session], T]) -> T:
        with self.transaction() as session:
            return fn(session)

    def dispose(self) -> None:
        self.engine.dispose()
