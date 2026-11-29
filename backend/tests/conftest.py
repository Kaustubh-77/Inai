"""Suite-wide safety net: a test that blocks (for example waiting on a WebSocket message that
never arrives) fails with the blocked test location instead of hanging the whole run.

Uses SIGALRM, so it is active only where the platform provides it (Linux CI). The limit can be
changed with ``INAI_TEST_TIMEOUT_S``; ``0`` disables it.
"""

import os
import signal
import traceback
from collections.abc import Iterator
from types import FrameType

import pytest

_LIMIT_S = int(os.environ.get("INAI_TEST_TIMEOUT_S", "60"))
# After a timeout, cleanup (closing test sockets) gets this long before it is interrupted too.
_CLEANUP_S = 10


class BlockedTestError(Exception):
    pass


def _test_frames(frame: FrameType | None) -> str:
    stack = traceback.extract_stack(frame)
    ours = [f for f in stack if "/tests/" in f.filename.replace("\\", "/")]
    return " <- ".join(
        f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in reversed(ours[-4:])
    )


@pytest.fixture(autouse=True)
def _timeout_guard() -> Iterator[None]:
    if _LIMIT_S <= 0 or not hasattr(signal, "SIGALRM"):
        yield
        return

    def on_alarm(_signum: int, frame: FrameType | None) -> None:
        signal.alarm(_CLEANUP_S)
        raise BlockedTestError(f"test blocked for {_LIMIT_S}s at {_test_frames(frame)}")

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(_LIMIT_S)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
