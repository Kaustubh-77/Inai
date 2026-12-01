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
`uv.lock` has not been generated yet: the development sandbox has no package-index access. Until it exists, `uv sync --locked` and CI fail by design. See the M1 readiness report.

## Rules
- No production credentials, no real user data, no audio persistence.
- Identity comes only from verified Firebase tokens (test doubles in tests).
- The language catalog starts empty; no language is verified without evidence.

## Required configuration (privacy and security, Prompt 14)
- `INAI_PRIVACY_NOTICE_VERSION` and `INAI_RECORDING_NOTICE_VERSION` (required): the current notice versions. A new recording is refused (`consent_required`, 4017) until the user has acknowledged both through `POST /v1/consents`. Change a version only together with the notice text the app shows; the app then asks again.
- `INAI_ENV` (`production` by default, or `staging`, `dev`): `FIREBASE_AUTH_EMULATOR_HOST` and `INAI_ASR_PROVIDER=fake` are refused outside `dev`.
- Run Uvicorn with `--ws-max-size` close to `INAI_MAX_CHUNK_BYTES` plus 4 KiB. The backend rejects control messages over 16 KiB after reading them; only the Uvicorn setting bounds what is read into memory.
- Access logs must not record query strings (`/v1/search?q=` carries search terms). Disable or redact them at the server or proxy.
- Database errors are logged without statement parameters (`hide_parameters`), so transcript text does not reach logs through SQL errors.
