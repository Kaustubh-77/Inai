# Implementation progress (16-prompt roadmap)

Update this file at each milestone so work can resume without repeating steps. Work is on branch `m1/backend-conversation-vertical-slice`; every commit and push needs the owner's approval.

| Prompt | Status | Evidence |
|---|---|---|
| 1-3 Environment, steering, specs | Done (earlier) | `.kiro/steering`, `.kiro/specs/inai-mvp` |
| 4 Platform/provider evaluation | Started; no provider selected | `docs/architecture/platform-provider-validation.md` |
| Backend audit | Done | Normalisation fixes, shared vectors; see below |
| 5 Shared RN app | Done (JS layer) | `app/`, `npm run check` (51 tests at the time; 148 now) |
| 6 Android native | Accepted (pending device tests) | `app/android/app/src/main/java/com/inai/audio/`, `docs/testing/android-device-test-plan.md` |
| 7 iOS native | **Pending**: needs macOS and Xcode | |
| 8 Audio transport (Android-first) | Accepted; CI-verified against the real backend (device tests pending) | `core/StreamClient.kt` and others. 68 JVM tests; 4 backend end-to-end tests pass in CI |
| Verification environment | GitHub Actions `integration-ci.yml` (Ubuntu, PostgreSQL 16 service): backend suite, JS checks, Android JVM tests, Android end-to-end against the real backend, emulator jobs (encrypted store, privacy screen, signed release, and since Prompt 16 an end-to-end recording path). Runs on pushes to `m1/**`; each push needs the owner's approval | `.github/workflows/integration-ci.yml`, `backend/tests/e2e/run_android_e2e.py` |
| 9 Backend completion | Implemented. Static checks pass locally; DB tests run only in CI | `transcripts.py`, `account.py`, `api/tools.py`, migration `0002`, `tests/api/test_tools.py` (31 tests), `docs/api/export-format.md` |
| 10 Provider adapter | Sarvam adapter implemented, mocked tests only | `asr/sarvam.py` |
| 11 Live transcription | App support done; device run pending | `docs/testing/live-transcription-e2e.md` |
| 12 Full-Day hybrid | Implemented; see the Prompt 12 section below | `days.py`, `SegmentDetector.kt`, `test_full_day.py` |
| 13 History, editing, offline store, sync | Implemented; CI-verified including the emulator store self-test (run 46395626095); device runtime unverified | `src/store`, `src/sync`, `com/inai/store`, validation doc D1 |
| 14 Privacy, security, accessibility | Accepted; CI-verified (run 46579061307, commit `282fb8f`) | `docs/audits/prompt14-privacy-security-accessibility.md` |
| 15 Android release preparation | Implemented; CI-verified (runs 46593937090 and 46596436741, commits `5395435` and `f0b1c24`) | `docs/release/android-release.md`, `docs/audits/prompt15-android-release.md`, `docs/legal/third-party-licenses.md` |
| 16 Final integration and handover | Implemented; CI-verified (run 46626659640, commit `bf9562a`; all five jobs including `android-e2e-record`) | `docs/handover.md`, `docs/audits/prompt16-integration.md`, `.kiro/specs/inai-mvp/tasks.md` (status and release tasks) |
| Demo recovery and local test ASR (2026-12-01/02) | Implemented; CI-verified (run 46936268415, commit `83f4037`; all 8 jobs succeeded, including `backend` against the CI PostgreSQL service). Locally: Ruff, mypy, pytest without a database (167 passed, 143 PostgreSQL tests skipped) and the full PostgreSQL suite (310/310 passed, 2026-12-02) | `asr/sherpa.py`, `streaming/registry.py` (pre-roll), `tests/e2e/fake_stream_server.py` (`--provider sherpa`, `--reuse-schema`), `docs/demo/2026-12-04-demo-runbook.md` |

## Blockers
- **Windows Application Control is permanent for this project.** It blocks psycopg's `pq` DLL, and `cryptography` when Python runs detached. Nothing may be changed or bypassed. Database-backed tests (backend suite, Android end-to-end) run in GitHub Actions. Since 2026-12-02 the backend suite can also run locally inside Docker Desktop Linux containers, where Application Control does not apply to Python: the full PostgreSQL suite on the current changes passed there (310/310 tests passed, with zero failures, errors or skips, in an isolated throwaway database on 2026-12-02); CI also passed on these changes (integration-ci run 46936268415, commit `83f4037`) and remains the reference. A local pure-Python driver (pg8000) was tried and removed: it does not support the libpq `options` the fixtures use, and would diverge from production. Locally runnable now: Ruff (standalone binary), mypy and pytest only for standard-library modules (a tooling-only Python 3.13 environment), Android JVM tests and builds, JS checks. The backend virtual environment itself is blocked on Windows, so full mypy and every backend test run in CI (Python 3.11, locked dependencies) or in the Docker containers described above.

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
- Preferences were held in memory until Prompt 14; they are now persisted in backup-excluded device settings (Android SharedPreferences).
- Native module name `InaiAudioEngine`, with events `InaiEngineState` and `InaiStreamEvent`. Codegen config is in `app/package.json`.
- Android engine: `AudioRecord` (source `VOICE_RECOGNITION`, 16-bit mono), 20 ms frames, `EnergyVad` behind the `VoiceActivityDetector` interface, `Chunker` with Full-Day gating and pre-roll, and a `ReplayBuffer` (wired into the transport since Prompt 8). Provisional values pending T4.1: 200 ms chunks, 300 ms pre-roll, VAD parameters. A user pause releases the microphone and is not a gap. OS silencing (calls) is an interruption with a gap and resumes automatically. A read error is an interruption that requires the user to resume. A process-death marker (stream id and timestamp only) produces `process_terminated` on the next launch.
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

## Prompt 13 History, transcript management, encrypted offline store, sync
- **Dependency gate:** op-sqlite 19.0.6 with SQLCipher 4.19.0; evidence and limits in the validation doc, section D1. Android build verified locally; device runtime and iOS unverified.
- **Key:** `com/inai/store` (`DatabaseKeyManager`, `KeystoreWrappingKey`, `InaiKeyStoreModule`); iOS `ios/Inai/LocalStore/InaiKeyStore.swift` is written but not compiled and not added to the Xcode project, and the ObjC++ TurboModule wrapper is still missing. Without it the iOS app runs online-only (fails closed).
- **Store (`src/store`):** forward-only migrations via `PRAGMA user_version`. Server tables are a cache of server values; `pending_ops` holds queued edits, and displayed values overlay them, so a pull never overwrites an unsynchronised edit. `original_text` immutable (trigger). No audio, tokens or keys. Wiped (file and key) on sign-out, with a warning if edits are unsynced; a store opened by a different account is cleared.
- **Sync (`src/sync/SyncEngine.ts`):** push queued operations in order with their id as `Idempotency-Key`, then pull `/v1/sync/changes` pages, each applied with its cursor in one transaction. `edit_conflict`/`rename_conflict` keep the operation as a conflict with the server value; the user picks "Keep my version" (re-sent with the server value as the new compare-and-set base) or "Use the other version". 401, 5xx and offline keep everything queued; 404 drops the edit (the entity was deleted); 410 `cursor_expired` downloads everything again, keeping queued edits. An edit made while an earlier one is being sent builds on it instead of replacing it.
- **Screens:** History reads the local store (day-wise, Full-Day sessions with their conversations, standalone conversations under their date), syncs on open and on Refresh, and offers offline search with the shared normalisation (unindexed LIKE, pending the T1.1 spike). Detail: edit with the original shown, revert to original, bookmark, rename, "not yet synced" labels and conflict choices. Without the store, both screens use the online API read-only.
- **Not done here (Prompt 13):** preferences in memory, the account-deletion UI and the privacy-screen wiring (all done in Prompt 14); split/merge/delete/export UI (online-only per A3), which is still not built.

### Prompt 13 verification and Android-first decision (2026-12)
- **Direction:** Inai is Android-first for the current MVP and competition deliverable. iOS native work (Swift engine wiring, Keychain wiring for the store, iOS tests) is deferred, not removed. **iOS encrypted offline storage is incomplete and deferred; iOS is not claimed to work.** The iOS store fails closed, and there is no unencrypted fallback on any platform.
- **Supply chain:** Gradle dependency verification is on (`app/android/gradle/verification-metadata.xml` and `verification-keyring.gpg/.keys`). Regenerate with `gradlew --write-verification-metadata sha256,pgp --export-keys <tasks>` and review the diff by hand. Details and the residual risk of the OpenSSL AAR are in the validation doc D1.
- **Notices:** `THIRD_PARTY_NOTICES.md` and `legal/licenses/` cover SQLCipher (BSD), OpenSSL (Apache-2.0) and op-sqlite (MIT). They must ship in the release build; an in-app licences screen is not built yet. The inventory for all other dependencies is still to do.
- **Android runtime verification (CI):** job `android-store-runtime` builds the debug APK (x86_64, dependency verification enforced), boots an API 34 emulator and runs `.github/scripts/android_store_selftest.sh`. The script drives `src/selftest/StoreSelfTest.tsx` in three phases with app restarts between them and inspects the files from outside the app with `run-as`. All checks passed in run 46395626095 (results in the validation doc D1). The self-test is reachable only through the CI-only entry `index.selftest.js` (used with `-PinaiBundleDebug`) and a launch extra that `MainActivity` reads only in debuggable builds. A normal `index.js` bundle was checked and contains no self-test code. **Still unverified:** hardware-backed Keystore (StrongBox/TEE) on physical devices, OEM Keystore behaviour, and backup/restore.

## Prompt 14 QA, privacy, accessibility and reliability (Android-first; accepted, CI-verified in run 46579061307)
- **Audit report:** `docs/audits/prompt14-privacy-security-accessibility.md` (T8.2 and T8.1 findings, status and evidence).
- **Consent (backend and app):** `POST /v1/consents`, consent state in `GET /v1/me`, and new streams refused with `consent_required` (4017) until the current notice versions (`INAI_PRIVACY_NOTICE_VERSION`, `INAI_RECORDING_NOTICE_VERSION`, now required) are acknowledged. The app gates per account on the server state, with a per-uid offline cache cleared on sign-out. The native client treats 4017 as terminal.
- **Account and device privacy:** Delete account in Settings; sign-out and deletion refused while recording; wipe failures shown; sync stopped before a wipe; privacy screen (`FLAG_SECURE`) through the new `InaiDeviceSettings` module; preferences persisted (backup-excluded SharedPreferences); capture start requires a resumed activity.
- **Backend hardening:** `hide_parameters`, type-only error logging, `INAI_ENV` guard for the Firebase emulator and the fake provider, 16 KiB text-message limit, strict cursor validation.
- **Accessibility:** persistent gap banner, haptics by default and on errors, scroll-safe recording controls, virtualised transcript detail, readable disabled buttons, 1.5 line height for headings, per-message action labels, selected state, themed status bar, live regions.
- **CI (verified in run 46579061307):** the emulator job also checks `FLAG_SECURE` (after enabling, after a cold start, after disabling), the device-settings file, backup refusal (`bmgr`), the absence of audio files and token-like values, and the release manifest (`usesCleartextTraffic=false`, `allowBackup=false`).
- **CI harness fixes (Prompt 14 CI):** each self-test phase now runs at most once per process. Run 46577390853 showed the root mounting twice, and the second `store-write` run deleted the key under the first. Product opens are not affected because native key creation is synchronised and never replaces a key. The privacy self-test also stores the `hideInAppSwitcher` preference as Settings does (run 46573430063 showed `AppContext` clearing a native-only flag on the cold start).
- **Verified locally:** Jest 120 of 120, tsc, ESLint (0 errors); Android JVM tests (68, 4 end-to-end skipped locally), lint and debug APK; the release-manifest values; the self-test exclusion from normal bundles and the release guard.
- **Not yet verified:** every physical-device case (`docs/testing/android-device-test-plan.md`, P1 to P14), and hardware-backed Keystore (emulator results are software-backed and are not evidence for it).

## Prompt 15 Android release preparation (CI-verified)
See `docs/audits/prompt15-android-release.md` (signing, staging, network policy, APK inspection, WebSocket limits, idempotency binding, log redaction, licences, Actions pins) and `docs/release/android-release.md`.

## Prompt 16 Final integration and handover (CI-verified in run 46626659640)
- **Integration audit:** `docs/audits/prompt16-integration.md`. Recording path, offline store and sync, account isolation, consent, deletion and encrypted storage were traced across app, native and backend. No protocol mismatch between Kotlin and Python was found. Defects fixed with regression tests; the rest are documented with reasons.
- **End-to-end validation path:** new CI job `android-e2e-record` and self-test phase `e2e-record` (`src/selftest/RecordSelfTest.tsx`, `.github/scripts/android_e2e_record.sh`). It records on an emulator with real AudioRecord from a synthetic host signal, through the real backend with the fake provider, to the encrypted store. It passed in run 46626659640 after five diagnosed failures (one test-harness defect, one wrong check field, one real app crash fixed as I18, and the headless emulator feeding the microphone silence, fixed by running the emulator on a virtual display). It is emulator evidence only.
- **Release blockers as tasks:** `tasks.md` Milestone 10 (T10.1 to T10.8), and a status table for every task.
- **Handover:** `docs/handover.md` (status, evidence, blockers, device requirements, demo readiness).

## Demo recovery, local test ASR and evaluation (2026-12-01 to 2026-12-02; committed in `ca73d95` and `83f4037`)
- **Docker-based demo setup on Windows:**
  - **Containers:** Docker Desktop runs PostgreSQL 16 (`inai-demo-pg`, no published port) and two test backends: `inai-demo-backend` with the fake provider on `127.0.0.1:8000`, and `inai-sherpa-backend` with the local Sherpa model on `127.0.0.1:8001`.
  - **Hardening:** images pinned by digest, all capabilities dropped, `no-new-privileges`, and read-only mounts for the source code, package environments and model.
  - **Application Control:** Python runs inside Linux containers, so Application Control does not apply and was not bypassed.
  - **Procedure:** `docs/demo/2026-12-04-demo-runbook.md`.
- **Database recovery:** after the original containers disappeared, the demo data was archived from the original volume (mounted read-only), verified file by file including modification times, and restored into a separate clone volume. The original volume was never mounted read-write or started. Migration version `0004_idempotency_operation`.
- **Local test ASR (`backend/src/inai_backend/asr/sherpa.py`, optional extra `sherpa`):**
  - **Model:** sherpa-onnx 2.0.3 with `sherpa-onnx-streaming-zipformer-en-2023-06-26`, pinned to Hugging Face revision `672fbf1b…` and checksum-verified before loading. It runs in-process, so no audio leaves the server.
  - **Decoding:** greedy search; end-of-utterance rules of 2.4 s, 1.2 s and 20 s; `pcm_s16le@16000`.
  - **Where it is used:** only by the test server (`--provider sherpa`), with a catalog entry labelled "English (open-source test model)" (`verified_limited`, `tests-only`). The production catalog stays empty.
- **Server pre-roll (`streaming/registry.py`):** at most 400 ms of in-memory lead-in, fed into each new provider session so the first word isn't cut off. It is cleared on pause, stop, gaps, rotation and errors, and never stored.
- **Test server (`tests/e2e/fake_stream_server.py`):** `--reuse-schema e2e_<hex>` attaches to an existing schema read-only (checked at head and never migrated). It is never dropped on exit.
- **Spelling corrections (approved):** whole-word `TO DAY`/`TO MORROW`/`TO NIGHT` → `TODAY`/`TOMORROW`/`TONIGHT`, and `HULLO`/`HALLO`/`HOLLO` → `HELLO`. They apply the same way to interim and final results. `HALLOW` and approximations of "Inai" are not mapped. New finals become `original_text`, existing transcripts are not rewritten, and `edited_text` is untouched.
- **Known limitations:**
  - English only and not validated for Indian English.
  - "Inai" is misrecognised ("Inay", "unite", "in e").
  - One-off errors such as "Hollow" and "Torea".
  - A rare false correction is possible ("to day care").
  - Possessive forms such as `TO DAY'S` are not corrected.
- **Nemotron:** evaluated offline on synthetic speech and **not adopted**: about 6× the compute and 5.5× the memory, and it doesn't fix "Inai". Figures are in `docs/handover.md` section 7.
- **Credential:** the local demo database credential was rotated on 2026-12-02 as a precaution. No credentials are in the repository or the documentation.
- **Checked:** Ruff format and lint, and mypy (CI configuration), are clean. pytest without a database: 167 passed, 143 skipped. Full PostgreSQL suite on the current changes: 310/310 tests passed, with zero failures, errors or skips, in an isolated throwaway database on 2026-12-02. CI: integration-ci run 46936268415 on commit `83f4037`, 8/8 jobs succeeded; the `backend` job ran the backend suite against the CI PostgreSQL service.
- **Not yet verified:**
  - the formal device plan (informal phone evidence is in `docs/testing/android-device-test-plan.md`);
  - Indian-English accuracy.
- **Local only, never commit:** `app/src/config.ts` (`DEV_TARGET='device'`, `devTestBackendAuth: true`).

## Android branding: launcher icon, start-up screen, notification icon (2026-12-02; uncommitted)
- **Scope:** Android only. No new dependency (no `core-splashscreen`), no Gradle or verification-metadata change, no JavaScript, backend or iOS change. `app/src/config.ts` untouched.
- **Source artwork:** `asset/inai_logo.png` (1376 × 768, opaque), read only and left unchanged (SHA-256 checked before and after). It is not committed. Provenance and usage rights are pending confirmation: `docs/legal/branding-artwork.md`.
- **Derivation:** the mark was cut out of the off-white backdrop with a fitted background model. Clearly opaque mark pixels keep their original colours; only the anti-aliased edge band is un-mixed from the background. The backdrop, vignette, drop shadow and everything outside the mark are excluded. Derived sizes use uniform high-quality bilinear downscaling only (no stretching, redrawing or recolouring; the monochrome and notification layers are white with the mark's alpha, as Android requires). The generator and working files are kept outside the repository.
- **Launcher icon:**
  - adaptive icon `mipmap-anydpi-v26/ic_launcher.xml` and `ic_launcher_round.xml`: white background (`@color/ic_launcher_background`), foreground and Android 13+ monochrome layers in `mipmap-{mdpi…xxxhdpi}` (108 dp canvas; mark about 52 × 64 dp, every pixel inside the 66 dp safe circle);
  - legacy icons for API 24–25 replaced in all five densities: `ic_launcher.png` (white rounded square) and `ic_launcher_round.png` (white circle).
- **Start-up screen (Option A, theme attributes):**
  - `MainActivity` starts with `LaunchTheme` (parent `AppTheme`), whose window background is white with the mark: `drawable/splash_screen.xml` with `drawable-{mdpi…xxxhdpi}/splash_logo.png` (mark about 118 dp, 1:1 at xxxhdpi) on API 24–30;
  - Android 12+ (`values-v31`): the system splash shows the adaptive launcher icon on `windowSplashScreenBackground` white; `drawable-v31/splash_screen.xml` then draws the same foreground layer at 288 dp, so the hand-over does not change the mark;
  - `MainActivity` restores `AppTheme`'s window background once React Native shows a view with its own background that fills the window (its first real screen), with a 15 s fallback, so start-up shows the mark instead of an empty or dark window. Privacy-screen and saved-state handling are unchanged;
  - white in light and dark mode.
- **Notification icon:** `drawable-{mdpi…xxxhdpi}/ic_stat_inai.png` (white silhouette on transparency, 24 dp); `RecordingService` uses `R.drawable.ic_stat_inai` instead of `R.mipmap.ic_launcher`. No other notification or recording change.
- **Checked (static only):** all 30 PNGs have the exact pixel sizes for their density, transparent corners, mark sizes within 3 px of the expected scaled size, launcher layers inside the safe circle, white-only monochrome and notification icons, and no light edge fringe. A preview sheet (launcher masks, safe zone, themed icon, legacy icons, notification icon, start-up mock-ups) was reviewed.
- **Checked (local build, 2026-12-03):** `:app:testDebugUnitTest` (68 tests, 0 failures, 4 skipped), `:app:lintDebug` (0 errors; no warnings in branding files) and `:app:assembleDebug` pass.
- **Checked (one Android 13 phone, debug build, dark mode, 2026-12-03):**
  - cold start (about 0.9 s to first frame): system splash with the mark on white, then the identical window splash, then the app's first screen, with no dark or blank frame (frames captured about every 200 ms, three runs). An earlier version restored the background on the first mounted view and showed a dark frame for about 0.2 s; fixed by waiting for a full-window view with a background;
  - launcher icon in the app drawer: centred and unclipped under the device's mask, no fringe;
  - recording start, pause, resume and stop: the notification uses `ic_stat_inai`, shows the ear silhouette and switches between "Inai is listening" and "Inai is paused"; the notification and service end on stop.
- **Not yet verified:**
  - the CI Android jobs;
  - cold start on API 24–30, and in light mode (the start-up screen is white in both modes by design);
  - the Android 13+ themed icon, the round icon and the legacy icons on a device;
  - the privacy screen (Recents thumbnail) and activity recovery after a system font-size change with this change;
  - the notification icon at mdpi (24 px), where the three wave lines merge; larger densities are clear.
- **Open:** artwork provenance and usage rights; a vector or transparent high-resolution master would make the Android 12+ start-up icon sharper (it is the launcher foreground, upscaled by the system).
