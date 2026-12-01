# Prompt 16: final integration audit

Date: 2026-12-01. Branch `m1/backend-conversation-vertical-slice`. Android-first; iOS deferred. Committed and pushed with approval (`c6f5559` and follow-up fixes up to `bf9562a`); CI-verified in run 46626659640 (all five jobs passed). Nothing was merged, released or deployed.

## Scope and method
Three traces across layers, each checked against the code before any change:
1. **Recording path:** Recording screen, `useRecording`, the engine wrapper and TurboModule, `InaiAudioEngineModule`, `AudioEngine`, `RecordingService`, `StreamClient` and `Protocol.kt`, then the backend `streaming/handler.py`, `service.py` and `protocol.py`, and the fake provider.
2. **Offline and account paths:** `LocalStore`, `LocalData`, `SyncEngine`, `AppContext`, Settings, `encryptedDriver`, the Android key store, and the backend `transcripts.py`, `account.py`, `consents.py` and `api/tools.py`.
3. **Documentation:** steering, specs, progress, audits, test plans, release and legal docs.

**Protocol check:** every message type, field name, enum value and close code was compared between Kotlin and Python. No mismatch was found. Sync payloads match `SyncPage` in the app.

## Defects and decisions
| # | Finding | Severity | Status | Change and evidence |
|---|---|---|---|---|
| I1 | A full resync after `cursor_expired` deleted the offline cache **before** downloading the replacement, so a failed download left history empty offline | Medium | Fixed | Page 0 is fetched first; the reset and that page commit in one transaction (`applyPage(..., { replaceAll })`). Test "keeps the offline cache when the full download fails after cursor_expired" |
| I2 | Sync pushed queued operations from a snapshot. An edit the user replaced while an earlier operation was in flight could still be sent, then its replacement conflicted with the user's own edit | Medium | Fixed | Each operation is re-read after it is marked in flight; a replaced or resolved one is skipped. Test "does not send a queued edit that was replaced before it was sent" |
| I3 | "Use the other version" on a *rejected* (not conflicting) edit overwrote the cached server correction or title with null; "Keep mine" re-queued it on a null base | Medium | Fixed | Only a real conflict writes the server value; a rejected operation retries on its original base. Two tests |
| I4 | 408 and 429 marked an edit as permanently rejected | Low | Fixed | Treated as retryable like 5xx. Tests for 408 and 429 |
| I5 | After `503 account_deletion_incomplete` (server data already deleted) the local store stayed readable until a retry | Medium | Fixed | The local store is wiped at once; the user stays signed in to retry. Test |
| I6 | `401 account_deleted` (deleted on another device, or the app killed mid-deletion) was treated like an expired token | Medium | Fixed | The consent check signs out on `account_deleted`, and sign-out wipes the store. Test |
| I7 | The store was wiped only when the user signed out from Settings; a forced sign-out (revoked or expired session) left the encrypted database and key at rest | Medium | Fixed | Any transition from signed in to signed out wipes a store that is still open (A12). Test |
| I8 | A failing `signOut()` threw out of the sign-out handler | Low | Fixed | Caught and reported with the existing "sign-out failed" notice |
| I9 | Wipe deleted the database file before its key; a failed file deletion left both | Low | Fixed | Key first (crypto-erase), then file; both are always attempted and the first failure is reported. Tests updated and added |
| I10 | The native file deletion ignored its outcome, so a failed file wipe was never reported | Low | Fixed (compiled; emulator check in the e2e job) | `deleteDatabaseFile` rejects with `delete_failed` if the file still exists afterwards |
| I11 | A `key_unavailable` store stays unavailable until restart (offline features off) | Low | **Accepted** | Recovering by wiping would destroy unsynced edits on a transient Keystore error. Failing closed keeps the data; revisit with device evidence (P2) |
| I12 | Sign-out with the store still opening counts 0 unsynced edits (no warning) | Low | Accepted | A brief window at start-up; documented |
| I13 | Preferences (caption size, contrast, privacy screen, language) are per device, not per account | Low | Accepted | Device-level accessibility settings; language is cleared on account change |
| I14 | Split with a client-chosen id of another user's conversation returns 409 `id_conflict` | Low | Accepted (as S15) | Requires guessing a random UUID |
| I15 | A rename dropped because its conversation was merged away is not shown to the user | Low | Open | The `dropped` count is returned but not displayed |
| I16 | The bundled CI build (`__DEV__` false) resolves `config` to the fail-closed `.invalid` endpoints, so the app UI cannot be driven against the test backend | Info | By design | The e2e self-test drives the engine, REST client and store directly; the UI is covered by Jest |
| I17 | A silent microphone produces no transcript: the server opens a provider session only for chunks the native VAD marks as speech | Info | By design | The e2e job feeds a synthetic speech-band signal into the emulator microphone |
| I18 | **App crash** (`ForegroundServiceDidNotStartInTimeException`) when a recording fails or stops before the foreground service has called `startForeground()`, for example a stream refused at once for consent, an already active stream, an unavailable language or failed authentication. Found by the e2e job (run 46609386328) | High | Fixed (CI-verified, runs 46619964783 onwards: the consent-refused start no longer crashes) | The engine never stops the service before `startForeground()`: a stop requested while the start is pending happens in `onServiceReady`, once the service is in the foreground; a later start of the same service is kept. Device check still needed |
| I19 | The signed staging release crashed once within 15 s of launch on the emulator (run 46606451760); crash details were not captured then | Medium (High once identified: a user-reachable crash) | **Open: cause identified, fix awaiting CI** | **T10.0 run 46636573128 (commit `4f6dd6d`)**: the new process-scoped smoke check caught the release app's own process (pid 5479) dying at start, with the trace `RuntimeException: Unable to start activity ... MainActivity` caused by `Fragment$InstantiationException: ... com.swmansion.rnscreens.ScreenStackFragment` caused by `IllegalStateException: Screen fragments should never be restored`. **Cause:** `MainActivity.onCreate` passed the saved state to `super.onCreate`; when Android recreates the activity with saved state (a configuration change the activity does not handle, such as the system font size, or a restore after process death), react-native-screens refuses to restore its fragments and the app crashes. **Fix:** `super.onCreate(null)` (react-native-screens requirement; the privacy-screen flag is still applied first). **Regression check:** `release_recreate_check` changes the system font size to 1.3 and back with the app running; the same process must survive with no crash or exit record (release smoke test and each cold-start shard). **Shown to detect the crash (step 1, run 46640532656, commit `6db8ff7`, fix not applied):** all four recreation checks (smoke test and shards 1 to 3) failed at font size 1.3 with this exact exception chain, while all 60 cold starts passed (20/20 per shard). The trace of the original run 46606451760 is still unread (job log needs an authenticated session), so it is not proven identical; the failure mode (staging process gone, no window, within 15 s of launch) matches. In the same run, cold-start shards 1 and 3 passed 20/20 each; shard 2 failed in the Gradle build before the emulator started (cause not visible; a failure-summary step is added). Earlier description: the release check is process-scoped (`.github/scripts/release_launch.sh`), and `android-release-cold-start` runs 3 emulator boots × 20 cold starts with evidence kept as artifacts. **Acceptance:** close I19 when the fix and the recreation regression check pass in CI, and all 60 cold starts pass; device case R4 (and a font-size change on a device) remains required |

## End-to-end validation path (new)
CI job `android-e2e-record` (`.github/workflows/integration-ci.yml`), self-test phase `e2e-record` (`app/src/selftest/RecordSelfTest.tsx`), driver `.github/scripts/android_e2e_record.sh`, signal `.github/scripts/make_test_signal.py`.

1. The runner starts PulseAudio with a null sink playing a synthetic signal (harmonic tone bursts and silences, no speech, no recording of anyone). The emulator runs with `-allow-host-audio`, so its virtual microphone receives it.
2. The test backend `tests/e2e/fake_stream_server.py` runs with the fake provider, loopback test-double tokens, a fresh PostgreSQL schema and `--require-consent`.
3. On the emulator (debug build, `RECORD_AUDIO` granted through adb), the self-test runs these checks:
   - **Consent:** a recording is refused before the notices are acknowledged, and accepted after.
   - **Recording:** real `AudioRecord` capture, connection, a `transcript.final`, and a clean stop.
   - **Server:** the conversation and the final are persisted, with `original_text` set and no edit.
   - **Encrypted store:** sync into the SQLCipher store, then a read after reopening.
   - **Offline edit:** the edit is queued while the backend is unreachable, then synced, with the original preserved on the server.
   - **Isolation:** another account sees nothing, either locally or on the server (404).
   - **Deletion:** account deletion works, the deleted account is refused, and the store is wiped.
4. The driver also checks from outside the app that the database and key are gone and that no audio files exist. A database sampler records accepted chunks and provider sessions, so a failure shows whether audio arrived and whether speech was detected.

**First CI run (46603586337, commit `c6f5559`): failed, test-harness defect.** The emulator microphone path worked as far as capture: real `AudioRecord` reached `capturing`. Consent enforcement, account isolation, deletion and the on-disk wipe checks all passed. The second stream (after consent) never connected and repeated `auth_token_unavailable`. The engine clears its in-memory token whenever capture stops or fails (by design: tokens never outlive a recording). The app hands a token over before every start and answers `auth.token_required` through `installTokenBridge`. The self-test had passed a token only once, before the refused stream, and installed no bridge. The self-test now follows the app's flow (the real `installTokenBridge` with a loopback test session, plus configure and token before each start), and logs the connectivity sequence and token requests. No product code or check was weakened.

**Status:** see `docs/progress.md` for the latest run.

**CI history of the job (commits after `c6f5559`), each failure diagnosed before the next change:**
| Run | Result | Finding | Change |
|---|---|---|---|
| 46603586337 | Failed | The self-test passed a token only once; the engine clears it after a failed capture | The self-test follows the app's token flow (test harness) |
| 46606451760 | Failed | Transport and backend worked (401 chunks accepted), but no chunk was speech; the connectivity check read the wrong field | Level and VAD diagnostics (debuggable builds only, numbers only); check reads `EngineStatus.connectivity` |
| 46609386328 | Failed | **App crash** `ForegroundServiceDidNotStartInTimeException` (I18); the emulator opened no PulseAudio stream | I18 fixed in `AudioEngine`; host and emulator audio diagnostics |
| 46619964783, 46623310724 | Failed | Capture at the correct frame rate, but every frame was digital silence (`max_dbfs=-120.0`); `hostmicon` returned OK, the QEMU binary links libpulse, yet the running headless emulator never connected to PulseAudio | Emulator runs with a window on a virtual X display (Xvfb) instead of `-no-window` |
| **46626659640** | **Passed** | All 21 in-app checks and the on-disk checks passed: consent refusal and acceptance, real `AudioRecord` capture, VAD detected the synthetic signal (`provider_sessions=1`), `transcript.final` received and persisted on the server with `original_text`, sync into the SQLCipher store, read after reopen, offline edit then sync with the original preserved, account isolation (local and server 404), account deletion (`account_deleted`), store and key gone, no audio files | |

The test was not weakened at any point: the recording path, the VAD gate and every assertion are unchanged since the first run, except the connectivity check, which now reads the field that actually carries connectivity. Running headless emulator audio through PulseAudio is not proven on GitHub runners. If the virtual microphone delivers silence, the job fails at `transcript_final_received`, and the server progress line will show `provider_sessions=0`. It is emulator evidence only; it says nothing about physical microphones, real speech or a real ASR provider.

## Local verification (2026-12-01)
| Check | Result |
|---|---|
| App: `tsc`, ESLint (0 errors), Jest | Passed; 148 tests (139 before, 9 new) |
| New regression tests against the old code (the fixed source files stashed, tests kept) | Store: 5 of the 6 new tests failed on the old code; the sixth ("keep mine" on a rejected edit) passes on both, because the old null base equals the original base in that fixture. Lifecycle: both new tests and the extended 503 test failed on the old code. The new encrypted-driver test was not run against the old code |
| Android: `testDebugUnitTest`, `lintDebug`, `assembleDebug` with the self-test bundle (arm64-v8a) | Passed; 68 JVM tests, 4 skipped (backend end-to-end, CI only); the self-test bundle contains the `e2e-record` phase |
| Backend: Ruff | Passed (changed file: `tests/e2e/fake_stream_server.py`) |
| Workflow YAML; `bash -n` on the new script; the synthetic signal (bursts at about -20 dBFS RMS, true silence between) | Passed |
| Backend PostgreSQL suite, mypy, all CI jobs including `android-e2e-record` | Passed in CI run 46626659640 (commit `bf9562a`): backend 220 tests (Python 3.11, strict mypy, Ruff); app-js; Android JVM 68 tests and 4 transport end-to-end tests; encrypted-store, privacy and release jobs; end-to-end recording |
