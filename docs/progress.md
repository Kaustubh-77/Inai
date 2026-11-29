# Implementation progress (16-prompt roadmap)

Update this file at each milestone so work can resume without repeating steps. Nothing is committed yet; all work is on branch `m1/backend-conversation-vertical-slice` pending owner approval.

| Prompt | Status | Evidence |
|---|---|---|
| 1-3 Environment, steering, specs | Done (earlier) | `.kiro/steering`, `.kiro/specs/inai-mvp` |
| 4 Platform/provider evaluation | Started; no provider selected | `docs/architecture/platform-provider-validation.md` |
| Backend audit | Done | Normalisation fixes, shared vectors; see below |
| 5 Shared RN app | Done (JS layer) | `app/`, `npm run check`: 51 tests pass |
| 6 Android native | Accepted (pending device tests) | `app/android/app/src/main/java/com/inai/audio/`, `docs/testing/android-device-test-plan.md` |
| 7 iOS native | **Pending**: needs macOS and Xcode | |
| 8 Audio transport (Android-first) | Accepted (pending real-backend CI run and device tests) | `core/StreamClient.kt` and others. 44 JVM tests pass; 3 backend end-to-end tests run in CI |
| Verification environment | GitHub Actions `integration-ci.yml` (Ubuntu, PostgreSQL 16 service): backend suite, JS checks, Android JVM tests, Android end-to-end against the real backend. **Needs the owner's approval to commit and push before it can run** | `.github/workflows/integration-ci.yml`, `backend/tests/e2e/run_android_e2e.py` |
| 9 Backend completion | Implemented. Static checks pass locally; DB tests run only in CI | `transcripts.py`, `account.py`, `api/tools.py`, migration `0002`, `tests/api/test_tools.py` (31 tests), `docs/api/export-format.md` |
| 10 Provider adapter | Sarvam adapter implemented, mocked tests only | `asr/sarvam.py` |
| 11 Live transcription | App support done; device run pending | `docs/testing/live-transcription-e2e.md` |
| 12 Full-Day hybrid | Implemented; see the Prompt 12 section below | `days.py`, `SegmentDetector.kt`, `test_full_day.py` |
| 13-16 | Not started | |

## Blockers
- **Windows Application Control is permanent for this project.** It blocks psycopg's `pq` DLL, and `cryptography` when Python runs detached. Nothing may be changed or bypassed. Database-backed tests (backend suite, Android end-to-end) run only in GitHub Actions. A local pure-Python driver (pg8000) was tried and removed: it does not support the libpq `options` the fixtures use, and would diverge from production. Locally runnable: Ruff, mypy, non-database pytest, test collection, Android JVM tests and build, JS checks.

## Local environment (this machine)
- PostgreSQL 16.4 portable at `%LOCALAPPDATA%\inai-pg` on port 55432 with trust auth (dev only). Start with `pgsql\bin\pg_ctl -D data -o "-p 55432" -l log.txt start`.
- Backend tests: `INAI_TEST_DATABASE_URL=postgresql+psycopg://inai@localhost:55432/postgres INAI_REQUIRE_DB=1 .venv\Scripts\python -m pytest`.
- uv is run as `python -m uv`. mypy's prebuilt wheel is blocked by Application Control, so it was rebuilt from source and is run as `.venv\Scripts\python -m mypy`.
- Node 26.13 and npm 11. No Xcode.
- Android toolchain (user-level, approved; SDK licence accepted by the owner): `%LOCALAPPDATA%\inai-tools\jdk-17` (Temurin 17.0.21.1) and `%LOCALAPPDATA%\inai-tools\android-sdk` (cmdline-tools 23.0, platform-tools 37.0.3, platforms;android-37.0, build-tools 37.0.0, cmake 3.22.1, ndk 27.1.12297006). No emulator or system images. The `android` CLI is always run with `--no-metrics`. Nothing was added to PATH; set `JAVA_HOME` and `ANDROID_HOME` per shell.
- Android build: `cd app/android && gradlew.bat :app:testDebugUnitTest :app:lintDebug :app:assembleDebug -PreactNativeArchitectures=arm64-v8a`. `local.properties` (git-ignored) holds `sdk.dir`.

## Decisions taken during implementation (reviewable)
- `GET /v1/languages` also returns `audio_formats` from the active adapter's capabilities, so clients never assume an audio format.
- Search normalisation v1: legacy Malayalam chillus are mapped to atomic code points, all Cf characters are removed, and NFC is applied again after case folding. Vectors live in `shared/test-vectors/`.
- App auth: `UnconfiguredAuthService` until a Firebase project is approved. A development-only preview skips sign-in, and its recording and history calls are rejected by the backend.
- Preferences are held in memory until the encrypted local store (T3.4, Prompt 13).
- Native module name `InaiAudioEngine`, with events `InaiEngineState` and `InaiStreamEvent`. Codegen config is in `app/package.json`.
- Android engine: `AudioRecord` (source `VOICE_RECOGNITION`, 16-bit mono), 20 ms frames, `EnergyVad` behind the `VoiceActivityDetector` interface, `Chunker` with Full-Day gating and pre-roll, and a `ReplayBuffer` (built and tested but not wired until the Prompt 8 transport). Chunks currently go to `DiscardingChunkSink`. Provisional values pending T4.1: 200 ms chunks, 300 ms pre-roll, VAD parameters. A user pause releases the microphone and is not a gap. OS silencing (calls) is an interruption with a gap and resumes automatically. A read error is an interruption that requires the user to resume. A process-death marker (stream id and timestamp only) produces `process_terminated` on the next launch.
- Audio format grammar: `pcm_s16le@<rate>`. `fake/any` captures at 16 kHz for development only.
- Transport (Prompt 8): `StreamClient` is plain Kotlin behind the `Transport`, `Scheduler` and `TokenProvider` interfaces, which the iOS engine mirrors in Swift.
  - Sequence numbers are assigned when a chunk enters the replay buffer and renumbered at each resync. The server accepts strictly in order, so nothing above its last accepted sequence was accepted.
  - At most 16 chunks are in flight. The replay window is 30 s (provisional, A8). Audio evicted from it becomes a `network_loss` (or `auth_expired`) gap, reported with start and end when the stream resyncs.
  - Pause is sent only after buffered audio has been sent. Stop drains the buffer, then sends `stream.end`, with a 10 s timeout.
  - After expiry, and only while capture is still running, a new stream starts with `continues_stream_id` and a fresh anchor at the current capture position. The server derives skew from the anchor, so the old anchor cannot be reused. Older buffered audio is not back-filled.
  - Terminal, never retried: remote end, already active, language unavailable, invalid conversation, protocol error, replaced, and three consecutive rejected fresh tokens.
- Tokens: the engine owns a `BridgeTokenProvider`. It asks JS for a fresh token (`auth.token_required`) before expiry for in-band `stream.reauth`, and on each reconnect after `auth_expired`. If JS is suspended, it never sends an expired token: it buffers and records gaps. A native Firebase provider (same interface) replaces it once a Firebase project exists.

## Prompt 9 decisions (reviewable)
- Edit, revert and rename are compare-and-set. A mismatch returns 409 with the current value. A request whose intended value is already stored succeeds, so retries are idempotent. `edited_text` must not be blank; null reverts. `search_text` follows the displayed text.
- Every synced row written gets its own `sync_rev` from one reserved block (`reserve_sync_revs`), so sync pages can split anywhere. Pull order is `(rev, kind, id)`.
- Delete, split and merge are refused (409 `conversation_recording`) while a slot-holding stream routes to the conversation, except split, which re-points the live stream to the new conversation. Deletes write content-free tombstones for the conversation and its messages, bookmarks and gaps.
- Lock order for split and merge: checkpoints `FOR UPDATE`, then conversations `FOR NO KEY UPDATE`. This matches final persistence and cannot deadlock with a concurrent final's foreign-key check.
- Search: per-user bounded substring scan over normalised `search_text` (LIKE with escaping, no index), pending the T1.1 spike.
- Sync: tombstones and idempotency records are pruned after `INAI_TOMBSTONE_RETENTION_DAYS` (default 30). `users.sync_floor_rev` records the pruned revision; an older non-zero cursor gets 410 `cursor_expired`.
- Account deletion deletes the database rows first (cascade), then closes live sockets, then deletes the Firebase user. If Firebase is unreachable the data is already gone; the client retries with the same token. `deleted_accounts` keeps only a SHA-256 of the subject for `INAI_DELETED_ACCOUNT_GUARD_HOURS` (default 24, longer than the 1-hour token lifetime) to block re-provisioning.
- Revocation: `check_revoked` (Firebase network call) is used on `stream.auth`, `stream.reauth` and `DELETE /v1/me`, not on every REST read. Identity-provider outages return 503 `auth_unavailable` (WebSocket: `server_error`), never "bad token".

## Prompt 10 (in progress)
- Provider-neutral adapter (`asr/base.py`) and fake provider already existed (T2.2). Added provider session rotation (T2.5): `streaming/rotation.py`, enforced in `handler._to_provider`. It is planned at silence near `max_session_duration_s` (margin `INAI_ROTATION_MARGIN_S`, capped at a quarter of the limit), forced when a chunk would exceed the limit, and idle after `idle_timeout_s` without audio. A forced rotation replays `rotation_overlap_ms` of recent audio (in memory, bounded) into the new session and drops its finals that end inside the overlap. **Documented limit:** a final spanning the boundary is kept and may repeat up to the overlap. All limits come from adapter capabilities; `None` disables the rule.
- The fake provider simulates a maximum session duration (it fails a session that exceeds it) for the tests in `tests/api/test_rotation.py`.
- **Real provider: blocked on owner decisions.** Provider approval (Sarvam is a candidate only), Sarvam's written STT retention, logging and training terms (unknown, see the validation doc A1 and A4), and an API key. No real audio is sent until these are recorded.
- Local environment: after `uv add websockets` re-synced the venv, Application Control also blocks `backend\.venv\Scripts\python.exe`. Locally only Ruff runs for the backend; mypy and all Python tests run in CI.
- **Sarvam adapter (approved for implementation and mocked tests only):** `asr/sarvam.py` targets the documented Realtime endpoint (evidence in the validation doc, section G). The key goes in the header only and is never logged or shown in `repr`. Audio frames are split at the 16,000-byte cap. Partials and finals are mapped with `start_s`/`end_s` converted to ms. Error codes, HTTP status and close codes map to retryable or non-retryable `AsrError`. Inactivity is a natural end. Malformed responses are bounded. Tests in `tests/test_sarvam_adapter.py` use a local mock WebSocket server only. `create_provider('sarvam')` refuses without `INAI_SARVAM_DATA_TERMS_VERIFIED=true` and `INAI_SARVAM_API_KEY`; neither is set anywhere. No language is marked verified.
- Handler: a provider session that ends on its own is no longer treated as live. The next speech opens a fresh session, and a chunk sent to a just-closed session is resent once to a new one. Idle rotation now triggers before the provider's inactivity limit (margin capped at a quarter of it).

## Prompt 11 (as far as possible without a real provider)
- The pipeline already connects native capture, `StreamClient`, backend, ASR adapter and app captions. Added a development-only `DevTestAuthService` (test-double `good:<subject>` tokens that only the loopback test backend accepts; `__DEV__` plus a local config flag, both off by default). Also added the active-language label on the recording screen, "View saved transcript" after Stop, and a device target switch for `adb reverse`.
- Device procedure: `docs/testing/live-transcription-e2e.md` (not yet run on a device).

## Prompt 12 Full-Day hybrid recording
- **Day lifecycle (backend):** `POST /v1/day-sessions` creates a day (at most one open day per user, partial unique index `one_open_day_per_user`; a second create gets 409 `day_already_open` with the open day's id). `GET /v1/day-sessions/{id}` returns the day with its conversations. `POST .../pause|resume` work only when no stream holds the slot (409 `day_recording`). `POST .../end` ends any stream recording into the day (close code `stream_ended`) and completes its conversations. While a stream records into the day, the stream drives the day's status: pause → paused, resume → active, expiry → interrupted, stream end → completed.
- **Streams:** `stream.start` with `mode=full_day_hybrid` and `day_session_id` and no conversation. Conversations are created lazily on the first final, so empty segments never exist. `segment.opened` (conversation id and source) is sent before that final. A stream that continues after expiry inherits the day and its routing. Migration `0003_full_day_segments` adds `day_session_id`, `segment_pending`, `boundary_at` and `previous_conversation_id` to `stream_checkpoints`.
- **Boundaries:** `segment.suggested` (native VAD silence) is applied only while `user_settings.auto_segmentation_enabled` is on; otherwise it is recorded as a session event. `segment.new` (manual New conversation) is always applied. Both are idempotent by event id (`session_events.client_event_id`) and answered with `audio.ack` plus `segment` = applied, recorded, pending, duplicate or not_full_day. A final for speech that started before the boundary still goes to the previous conversation. `INAI_MAX_SEGMENT_S` optionally caps segment length (off by default).
- **Android:** `SegmentDetector` (provisional 2 s of silence after speech; one boundary per pause; reset on pause and interruption; OS-silenced audio never counts) runs on every frame before gating. `StreamClient` queues boundaries with a stable event id, resends them after reconnect, moves unacknowledged ones to a replacement stream (rebased offsets), and Stop waits for their acknowledgement. The bridge requires `conversationId` for specific mode and `daySessionId` for Full-Day.
- **App:** Start my day opens the day (or continues the open one), then starts capture with `daySessionId`. The timeline shows segment markers ("Conversation started", "New conversation", "New conversation (after a pause)"). End day stops capture, then calls `POST .../end` as best effort. After stopping, "View this day" opens History.
- **Robustness fix:** an unexpected error while persisting a final used to stop the results task silently. It now logs, drops the provider session, records the unfinalised audio as a `provider_error` gap and warns the client; the next speech opens a new session.
- **CI:** a per-test 60 s SIGALRM guard (`backend/tests/conftest.py`) fails a blocked test with its location instead of hanging the job. JUnit now includes captured logs, and failure annotations show the last server error lines.
- **Unverified:** device behaviour (screen lock, background, OEM battery limits over a full day), battery and data cost of VAD-gated Full-Day streaming (T6.5), VAD false negatives with target users (A7) and the silence threshold (T6.2), and iOS.
