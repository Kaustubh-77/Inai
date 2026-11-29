"""Publishes JUnit results as GitHub Actions annotations (counts plus first failures).

Annotations are readable through the public check-runs API, so results can be verified without
log access. Test data is synthetic; messages are truncated to their first line.

Usage: python junit_annotations.py <label> <junit xml file or directory>...
"""

import sys
import xml.etree.ElementTree as ET  # noqa: S405 (CI-generated reports)
from pathlib import Path

MAX_FAILURES = 25


def _files(paths: list[str]) -> list[Path]:
    found: list[Path] = []
    for p in map(Path, paths):
        found += sorted(p.glob("*.xml")) if p.is_dir() else [p] if p.exists() else []
    return found


def _escape(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "").replace("\n", "%0A")


def main() -> int:
    label, paths = sys.argv[1], sys.argv[2:]
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    failures: list[str] = []
    skipped: list[str] = []
    for file in _files(paths):
        root = ET.parse(file).getroot()  # noqa: S314
        suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
        for suite in suites:
            for key in totals:
                totals[key] += int(suite.get(key, "0"))
            for case in suite.iter("testcase"):
                name = f"{case.get('classname', '')}::{case.get('name', '')}"
                problem = case.find("failure")
                if problem is None:
                    problem = case.find("error")
                if problem is not None:
                    text = (problem.get("message") or problem.text or "").strip()
                    lines = [line for line in text.splitlines() if line.strip()][:3]
                    # Server-side errors logged during the test (junit_logging), last few only.
                    captured = "\n".join(
                        (node.text or "")
                        for node in (case.find("system-out"), case.find("system-err"))
                        if node is not None
                    )
                    errors = [
                        line.strip()[:200]
                        for line in captured.splitlines()
                        if "Error" in line or "Exception" in line
                    ][-3:]
                    detail = " | ".join(lines)[:600]
                    if errors:
                        detail += " || server: " + " | ".join(errors)
                    failures.append(f"{name} -> {detail}")
                elif case.find("skipped") is not None:
                    skipped.append(name)
    summary = ", ".join(f"{k}={v}" for k, v in totals.items())
    print(f"::notice title={label} results::{summary}")
    if skipped:
        print(f"::notice title={label} skipped::{_escape('; '.join(skipped)[:900])}")
    for item in failures[:MAX_FAILURES]:
        print(f"::error title={label} failure::{_escape(item)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
