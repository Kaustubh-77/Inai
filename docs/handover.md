# Inai handover (Prompt 16, 2026-12-01)

Android-first MVP of an accessibility-first live-caption app for deaf and hard-of-hearing people. **Not production-ready:** the release blockers below are open. iOS is deferred. Nothing has been released or deployed.

## 1. Where things are
| Area | Location |
|---|---|
| Product, architecture and rules | `.kiro/steering/*.md` |
| Requirements, design, tasks with status, release-blocker tasks T10.1 to T10.8 | `.kiro/specs/inai-mvp/` |
| Progress log and decisions | `docs/progress.md` |
| Audits | `docs/audits/prompt14-privacy-security-accessibility.md`, `prompt15-android-release.md`, `prompt16-integration.md` |
| Release build, environments, signing | `docs/release/android-release.md` |
| Licences | `docs/legal/third-party-licenses.md`, `app/scripts/license-inventory.js` |
| Device test plan (not run) | `docs/testing/android-device-test-plan.md` |
| Manual live-caption run with the fake provider | `docs/testing/live-transcription-e2e.md` |
| Provider and platform evidence | `docs/architecture/platform-provider-validation.md` |
| CI | `.github/workflows/integration-ci.yml` (jobs `backend`, `app-js`, `android-transport`, `android-store-runtime`, `android-e2e-record`) |

## 2. Implemented, verified, untested
**Verified** means automated tests ran and passed in GitHub Actions or locally. It does not mean tested on a physical device, with real speech, or with a real speech provider.

| Capability | Implemented | Verified (how) | Still untested |
|---|---|---|---|
| Backend REST API (account, consent, conversations, days, edit/revert, bookmarks, split/merge, delete, export, search, sync, account deletion) | Yes | PostgreSQL suite in CI (220 tests, run 46593937090) | Production deployment; load |
| Firebase ID-token verification (server) | Yes | Test doubles in CI | A real Firebase project |
| WebSocket streaming (auth, resume, expiry, one active stream, gaps, rotation, limits) | Yes | CI with the fake provider | Real provider, real networks |
| Fake ASR provider | Yes (development and tests only; refused outside `INAI_ENV=dev`) | CI | n/a |
| Sarvam adapter | Yes, **disabled** | Mocked tests only | Never called; data terms unverified |
| Android native engine (AudioRecord, VAD, chunker, foreground service, replay buffer, transport) | Yes | JVM tests; transport end-to-end against the real backend in CI (4 tests) | Physical microphones, OEM behaviour, screen lock, calls, long sessions |
| End-to-end recording on Android (microphone to backend to encrypted store) | Yes (Prompt 16 CI job) | Emulator in CI (run 46626659640): virtual microphone fed a synthetic signal, fake provider | Physical device; real speech; a real provider |
| App UI (recording, history, detail, edit, settings, consent, deletion) | Yes | Jest (148 tests) | TalkBack, 200% font, Indic rendering on a device; deaf and hard-of-hearing users |
| Encrypted offline store (SQLCipher, Keystore-wrapped key, wipe, backup exclusion) | Yes | Jest; emulator self-test in CI | Hardware-backed Keystore; OEM Keystore; restore to a new device |
| Offline edits and sync (compare-and-set, conflicts, cursor expiry) | Yes | Jest; emulator e2e job (run 46626659640) | Device, poor networks |
| Privacy screen (FLAG_SECURE) | Yes | Emulator in CI | Device recents thumbnail |
| Signed release build and guards | Yes | CI (throwaway key), APK inspection, emulator launch | Real upload key; Play |
| App sign-in (Firebase) | **No** (T10.1) | n/a | n/a |
| Split, merge, export, delete UI | **No** (APIs only) | n/a | n/a |
| Verified languages | **None** (catalog empty) | n/a | T8.3 |
| iOS | Deferred | No | Everything |

## 3. Running it
- **CI:** pushes to `m1/**` run every job. Database-backed backend tests run only there, because Windows Application Control on the development machine blocks the backend's Python environment. Do not bypass it.
- **App checks (local):** `cd app && npm ci && npm run check`.
- **Android (local):** set `JAVA_HOME` and `ANDROID_HOME`, then `cd app/android && gradlew.bat :app:testDebugUnitTest :app:lintDebug :app:assembleDebug -PreactNativeArchitectures=arm64-v8a`.
- **Release build:** see `docs/release/android-release.md`. It needs `-PinaiEnvironment`, the endpoints and an upload key from environment variables, and refuses the debug key.
- **Backend (Linux or macOS, or CI):** `cd backend && uv sync --locked && uv run pytest` with `INAI_TEST_DATABASE_URL` pointing at PostgreSQL 16. Required production configuration and limits: `backend/README.md`.

## 4. Remaining production blockers
Each blocker is a task in `tasks.md` Milestone 10:
- **T10.1 Firebase sign-in:** release builds cannot sign in.
- **T10.2 Deployment:** staging deployment and production preparation. The cloud vendor and region are undecided. Proxy limits per IP, no query strings in access logs, `--ws-max-size`, monitoring, backups and the backup retention period are all still needed.
- **T10.3 Signing:** upload-key custody and Play App Signing.
- **T10.4 Notices:** in-app third-party licence notices.
- **T10.5 Legal and provider terms:** the legal and privacy review, including bystander recording, and the verified ASR provider data terms. Live Sarvam processing stays disabled until the owner approves it.
- **T10.6 Devices:** physical Android device testing and user testing with deaf and hard-of-hearing participants.
- **T10.7 Play:** foreground-service and Data Safety declarations.
- **T10.8 Dependencies and accepted risks:** a dependency vulnerability review, and a fresh decision on each accepted risk:
  - REST routes do not check token revocation (S14).
  - The request body is not part of the idempotency binding.
  - The rate-limit defaults are not measured.
  - R8 minification is off.
  - Preferences are per device, not per account.
  - The store fails closed on `key_unavailable`.

Other open decisions are the initial UI locales, the sign-in methods, VAD false-negative evaluation before Full-Day gating (A7), and the search strategy spike (T1.1).

Fixed on the emulator, device verification outstanding: the signed staging release crashed when Android recreated its activity with saved state (React Native Screens: "Screen fragments should never be restored"), for example after a system font-size change or a restore after process death (Prompt 16 audit I19, T10.0). It was fixed in commit `f5ef652` and verified in CI run 46643465078: 60/60 cold starts, and 4/4 recreation checks surviving font size 1.3 and back. Since the fix, the app reopens on its first screen after a process-death restore. Still outstanding:
- device case R4;
- font-size, locale and display-size changes on a physical device (R7);
- the original trace of run 46606451760, which is unread (it needs a signed-in GitHub session), so that first crash is not proven to be the same one;
- one unexplained cold-start shard build failure in run 46636573128.

## 5. Physical-device testing requirements
- **What to run:** `docs/testing/android-device-test-plan.md`, cases A1–A17 (capture lifecycle), P1–P14 (Keystore, privacy screen, consent, deletion, TalkBack, font scaling, Indic scripts, long transcripts, haptics, background start, long network loss) and R1–R7 (release builds: side-by-side install, user CA interception, misconfigured endpoint, lifecycle, `run-as` and backup, upgrade, and activity recreation after font-size, display-size and language changes and a process-death restore).
- **Devices:** at least two physical devices from different OEMs and Android versions, with one of them a current Android release. Record the model, Android version, OEM skin, build and date for every case.
- **Builds:** a staging release build signed with a non-debug key (`com.inai.staging`) for the R cases. A debug build against the loopback backend (`docs/testing/live-transcription-e2e.md`) for capture cases until T10.1 and T10.2 exist.
- **Not acceptable as evidence:** emulator results (CI) and the synthetic test signal. Neither is evidence for physical microphones, hardware Keystore, OEM battery limits or real speech.

## 6. Competition-demo readiness
- **What can be demonstrated honestly today:**
  - **Live captions with the fake provider:** Android, a debug build with the local loopback backend, and the development sign-in switched on locally only (`docs/testing/live-transcription-e2e.md`). The captions read `[fake transcript] ...` and are not speech recognition.
  - **The app's other features:**
    - consent notices;
    - Specific and Full-Day recording controls with visible state and haptics;
    - capture-gap banners;
    - day-wise history;
    - editing with the original preserved, and revert;
    - bookmarks and offline search;
    - offline reading and editing with later sync;
    - caption size and high contrast;
    - the privacy screen;
    - account deletion.
- **What it needs:** a machine where the backend can run with PostgreSQL 16. This Windows machine cannot, because of Application Control. It also needs the phone or emulator on the same machine through `adb reverse` or `10.0.2.2`.
- **What cannot be demonstrated:**
  - real transcription in any language (no provider is enabled, and no language is verified);
  - sign-in with a real account;
  - a deployed backend;
  - iOS;
  - Play Store installation.
- **What to say:** state these limits on screen or in the narration. Do not present fake-provider captions as speech recognition, and do not claim support for any Indian language before T8.3.
- **Readiness:** ready for a clearly labelled functional demo with the fake provider, pending one rehearsal on the demo machine. The rehearsal has not been done. Not ready for a demo of real speech recognition.

## 7. Incident and data notes
- No production data exists. CI uses only synthetic text, synthetic audio, test-double tokens and throwaway keys.
- Raw audio is never stored. The replay buffer is memory-only and bounded. The emulator jobs check app storage for audio files.
- A leaked token cannot appear in server logs through URLs, because query strings are redacted from Uvicorn's logs. Proxies must be configured to do the same (T10.2).
