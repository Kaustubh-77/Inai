"""Runs the Android transport end-to-end tests against the test-only backend (Prompt 8).

Starts ``fake_stream_server`` in-process on a background thread (loopback only), runs the
Gradle ``BackendEndToEndTest`` with ``INAI_E2E_BASE_URL`` set, then stops the server and drops
its schema. It fails unless all end-to-end tests actually ran and passed, so a missing
environment can never look like a pass. Usage (from ``backend/``):

    INAI_TEST_DATABASE_URL=... python -m tests.e2e.run_android_e2e

Used by ``.github/workflows/integration-ci.yml``.
"""

import os
import subprocess
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import uvicorn

from tests.e2e.fake_stream_server import build, cleanup

PORT = 8765
EXPECTED_TESTS = 4
APP_ANDROID = Path(__file__).resolve().parents[3] / "app" / "android"
REPORT = (
    APP_ANDROID
    / "app/build/test-results/testDebugUnitTest/TEST-com.inai.audio.core.BackendEndToEndTest.xml"
)


def _wait_ready() -> bool:
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{PORT}/v1/languages",
                headers={"Authorization": "Bearer good:probe"},
            )
            with urllib.request.urlopen(req, timeout=2) as response:  # noqa: S310 (loopback)
                if response.status == 200:
                    return True
        except OSError:
            time.sleep(0.3)
    return False


def _check_report() -> int:
    if not REPORT.exists():
        print("end-to-end report missing", file=sys.stderr)
        return 1
    suite = ET.parse(REPORT).getroot()  # noqa: S314 (local file written by Gradle)
    counts = {k: int(suite.get(k, "0")) for k in ("tests", "failures", "errors", "skipped")}
    print(
        "BackendEndToEndTest: tests={tests} failures={failures} errors={errors} "
        "skipped={skipped}".format(**counts)
    )
    ok = (
        counts["tests"] == EXPECTED_TESTS
        and counts["failures"] == 0
        and counts["errors"] == 0
        and counts["skipped"] == 0
    )
    return 0 if ok else 1


def main() -> int:
    url = os.environ.get("INAI_TEST_DATABASE_URL")
    if not url:
        print("INAI_TEST_DATABASE_URL is required", file=sys.stderr)
        return 2
    app, resources = build(url, grace=3.0)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        if not _wait_ready():
            print("test server did not start", file=sys.stderr)
            return 1
        env = {**os.environ, "INAI_E2E_BASE_URL": f"http://127.0.0.1:{PORT}"}
        gradle = APP_ANDROID / ("gradlew.bat" if os.name == "nt" else "gradlew")
        result = subprocess.run(  # noqa: S603 (fixed local command)
            [
                str(gradle),
                ":app:testDebugUnitTest",
                "--tests",
                "com.inai.audio.core.BackendEndToEndTest",
                "--rerun",
                "--console=plain",
            ],
            cwd=APP_ANDROID,
            env=env,
            check=False,
        )
        report = _check_report()
        return result.returncode or report
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        cleanup(resources)


if __name__ == "__main__":
    sys.exit(main())
