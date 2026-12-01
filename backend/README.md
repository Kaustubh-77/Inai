# Inai backend

FastAPI backend for the Inai MVP. Requirements, design and tasks: `.kiro/specs/inai-mvp/`.

## Approved stack (M1)
Python 3.11, uv, FastAPI, Uvicorn, SQLAlchemy 2, Alembic, firebase-admin, pytest, PostgreSQL 16 (local-only for development). Authentication is tested with test doubles; the Firebase emulator is not used yet.

## Setup
```bash
cd backend
uv lock            # first time only; commit uv.lock
uv sync --locked   # creates .venv with exact locked versions
```

## Quality checks
```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest
```

## Status
`uv.lock` is committed; CI runs `uv sync --locked`, Ruff, mypy (strict) and pytest against PostgreSQL 16 (`.github/workflows/integration-ci.yml`).

## Rules
- No production credentials, no real user data, no audio persistence.
- Identity comes only from verified Firebase tokens (test doubles in tests).
- The language catalog starts empty; no language is verified without evidence.

## Required configuration (privacy and security, Prompt 14)
- `INAI_PRIVACY_NOTICE_VERSION` and `INAI_RECORDING_NOTICE_VERSION` (required): the current notice versions. A new recording is refused (`consent_required`, 4017) until the user has acknowledged both through `POST /v1/consents`. Change a version only together with the notice text the app shows; the app then asks again.
- `INAI_ENV` (`production` by default, or `staging`, `dev`): `FIREBASE_AUTH_EMULATOR_HOST` and `INAI_ASR_PROVIDER=fake` are refused outside `dev`.
- Run Uvicorn with `--ws-max-size` close to `INAI_MAX_CHUNK_BYTES` plus 4 KiB. The backend rejects control messages over 16 KiB after reading them; only the Uvicorn setting bounds what is read into memory.
- Database errors are logged without statement parameters (`hide_parameters`), so transcript text does not reach logs through SQL errors.

## WebSocket limits (Prompt 15)
`/v1/stream` closes a socket with `rate_limited` (4029) when a limit is exceeded. The app retries with a slow backoff; a recording becomes `reconnect_pending` and resumes, and any lost audio is a capture gap. Defaults are initial abuse bounds above normal use; tune them by measurement before production.

| Variable | Default | Bounds |
|---|---|---|
| `INAI_WS_MAX_PENDING_AUTH` | 100 | Sockets per process waiting for `stream.auth` (each waits at most `INAI_WS_AUTH_TIMEOUT_S`) |
| `INAI_WS_MAX_CONNECTIONS_PER_USER` | 3 | Authenticated sockets per user at once |
| `INAI_WS_USER_CONNECTS_PER_MINUTE` | 20 | New authenticated sockets per user (burst, refilled over a minute) |
| `INAI_WS_TEXT_BURST`, `INAI_WS_TEXT_PER_S` | 50, 10 | Control messages per socket |
| `INAI_WS_AUDIO_FRAMES_BURST`, `INAI_WS_AUDIO_FRAMES_PER_S` | 600, 50 | Audio frames per socket (the burst covers reconnect replay) |
| `INAI_WS_AUDIO_BYTES_BURST`, `INAI_WS_AUDIO_BYTES_PER_S` | 16 MiB, 512 KiB | Audio bytes per socket; the burst must be at least `INAI_MAX_CHUNK_BYTES` |

These limits are per process. **The deployment must also** limit unauthenticated connections and request rates per client IP at the reverse proxy or load balancer, because the process cannot attribute them before a token is verified, and limits do not add up across instances.

## Logs and query strings (Prompt 15)
- The backend redacts query strings from Uvicorn's access log and WebSocket connection lines (`/v1/search?[redacted]`). `/v1/search?q=` carries search terms.
- **The deployment must also** disable or redact query strings in every proxy, load-balancer and platform access log in front of the server; the backend cannot filter those.

## Idempotency keys (Prompt 15)
Each `Idempotency-Key` is bound to the operation and target IDs it was first used for (migration 0004; names and IDs only, never request content). Reusing a key for a different operation returns 422 `idempotency_key_reused` and changes nothing. The request body is not part of the binding: a retry with the same key and target but a different body returns the result of the first request. Keys written before 0004 are accepted as before until pruned.
