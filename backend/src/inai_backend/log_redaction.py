"""Redacts URL query strings from server log records (Prompt 15, audit S17).

``/v1/search?q=`` carries search terms (personal content), and a misbehaving client could put a
token in a query string. Uvicorn logs the full path with its query in the access log
(``uvicorn.access``) and when a WebSocket connects (``uvicorn.error``). This filter replaces every
query string in those records with ``?[redacted]``; the path is kept for diagnosis.

It covers this process only. A reverse proxy or load balancer in front of the server keeps its
own access logs, which must be configured not to record query strings (backend/README.md).
"""

import logging
import re

REDACTED = "?[redacted]"
# A URL path followed by a query: "/v1/search?q=x" (possibly inside a longer message).
_PATH_WITH_QUERY = re.compile(r"(/[^\s?\"']*)\?[^\s\"']*")
LOGGERS = ("uvicorn.access", "uvicorn.error")


def redact_query(value: str) -> str:
    return _PATH_WITH_QUERY.sub(lambda m: m.group(1) + REDACTED, value)


class QueryStringRedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_query(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact_query(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {
                k: redact_query(v) if isinstance(v, str) else v for k, v in record.args.items()
            }
        return True


def install_log_redaction() -> None:
    """Adds the filter to Uvicorn's loggers once (idempotent)."""
    for name in LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, QueryStringRedactionFilter) for f in logger.filters):
            logger.addFilter(QueryStringRedactionFilter())
