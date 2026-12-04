# Inai handover (Prompt 16, 2026-12-01; demo and local-ASR update 2026-12-02)

Android-first MVP of an accessibility-first live-caption app for deaf and hard-of-hearing people. **Not production-ready:** the release blockers below are open. iOS is deferred. No production release or deployment exists. A debug-build demo pre-release, `v1.0.0-demo` (Android arm64, local backend required, no hosted backend), was published on 2026-12-03. The tag points at commit `5c8e933`, a documentation-only change on top of `83b92f8`, the last commit with a full CI run. The published APK was built from that source plus two uncommitted local overrides in `app/src/config.ts` (`DEV_TARGET = 'device'` and `devTestBackendAuth: true`); the committed defaults at the tag differ, so the tag alone does not reproduce the demo's configuration.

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
| Local Sherpa test provider (`asr/sherpa.py`: sherpa-onnx 2.0.3, streaming Zipformer English model pinned to a published revision and checksum-verified before loading; whole-word spelling corrections) | Yes, **experimental, test server only** (`tests/e2e/fake_stream_server.py --provider sherpa`, catalog entry "English (open-source test model)", status `verified_limited`, evidence `tests-only`) | Unit tests with a scripted recogniser and one real-model test on the model's own sample (local, 2026-12-02); informal phone demo runs | Indian English, conversational speech, noise, accuracy at scale; not offered in the production catalog |
| Server pre-roll (`streaming/registry.py` `PreRoll`, 400 ms, memory only) | Yes | Unit and API tests. Full PostgreSQL suite on the current changes: 310/310 tests passed, with zero failures, errors or skips, in an isolated throwaway database on 2026-12-02. CI: integration-ci run 46936268415 (commit `83f4037`), 8/8 jobs succeeded, backend suite against the CI PostgreSQL service | Formal physical-device cases; a production provider |
| Sarvam adapter | Yes, **disabled** | Mocked tests only | Never called; data terms unverified |
| Android native engine (AudioRecord, VAD, chunker, foreground service, replay buffer, transport) | Yes | JVM tests; transport end-to-end against the real backend in CI (4 tests) | Physical microphones, OEM behaviour, screen lock, calls, long sessions |
| End-to-end recording on Android (microphone to backend to encrypted store) | Yes (Prompt 16 CI job) | Emulator in CI (run 46626659640): virtual microphone fed a synthetic signal, fake provider. Informal demo runs on one physical phone (2026-12-01 and 2026-12-02) with the fake and the local Sherpa providers, and on 2026-12-03 with the local Sherpa provider on the branded build (captions, saved finals, History) | Formal physical-device cases; a production provider |
| App UI (recording, history, detail, edit, settings, consent, deletion) | Yes | Jest (148 tests) | TalkBack, 200% font, Indic rendering on a device; deaf and hard-of-hearing users |
| Encrypted offline store (SQLCipher, Keystore-wrapped key, wipe, backup exclusion) | Yes | Jest; emulator self-test in CI | Hardware-backed Keystore; OEM Keystore; restore to a new device |
| Offline edits and sync (compare-and-set, conflicts, cursor expiry) | Yes | Jest; emulator e2e job (run 46626659640) | Device, poor networks |
| Privacy screen (FLAG_SECURE) | Yes | Emulator in CI | Device recents thumbnail |
| Signed release build and guards | Yes | CI (throwaway key), APK inspection, emulator launch | Real upload key; Play |
| App sign-in (Firebase) | **No** (T10.1) | n/a | n/a |
| Split, merge, export, delete UI | **No** (APIs only) | n/a | n/a |
| Verified languages | **None** in the production catalog (empty). The test server's catalog has one test-only English entry for the local Sherpa model | n/a | T8.3 |
| iOS | Deferred | No | Everything |

## 3. Running it
- **CI:** pushes to `m1/**` run every job. Database-backed backend tests run only there, because Windows Application Control on the development machine blocks the backend's Python environment. Do not bypass it.
- **App checks (local):** `cd app && npm ci && npm run check`.
- **Android (local):** set `JAVA_HOME` and `ANDROID_HOME`, then `cd app/android && gradlew.bat :app:testDebugUnitTest :app:lintDebug :app:assembleDebug -PreactNativeArchitectures=arm64-v8a`.
- **Release build:** see `docs/release/android-release.md`. It needs `-PinaiEnvironment`, the endpoints and an upload key from environment variables, and refuses the debug key.
- **Backend (Linux or macOS, or CI):** `cd backend && uv sync --locked && uv run pytest` with `INAI_TEST_DATABASE_URL` pointing at PostgreSQL 16. Required production configuration and limits: `backend/README.md`.
- **Local demo on this Windows machine (Docker Desktop, 2026-12-02):** PostgreSQL and both test backends run as Linux containers, so Windows Application Control does not apply to their Python and nothing on Windows is changed or bypassed. Containers, startup order, phone port mappings, Metro and health checks: `docs/demo/2026-12-04-demo-runbook.md`. The database credential is not in the repository or the docs.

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

## 6. Competition-demo readiness (updated 2026-12-02; publication status and device-evidence summary added after the `v1.0.0-demo` pre-release)
- **Publication status:** pre-release `v1.0.0-demo` (tag commit `5c8e933`) with one asset, `inai-1.0-demo-arm64-debug.apk` (debug build, arm64-v8a only, embedded JavaScript). It needs a locally run backend; nothing is hosted or deployed. Judge instructions: `docs/demo/judge-local-setup.md`. Source relationship: see the first paragraph of this document. The APK is not claimed to be exactly reproducible from the tag.
- **Physical-device evidence (informal, one Android 13 phone, debug builds; no formal case passed):**
  - **Physical-device testing reported:** onboarding and consent, Specific Conversation recording, pause, resume and stop, the recording notification, live interim and final captions (fake provider and local Sherpa model), saved finals, History, the transcript detail screen and editing. Source: `docs/testing/android-device-test-plan.md` and `docs/progress.md`. Those runs used JavaScript served by Metro. Installation and start-up of the published embedded-JavaScript APK is reported by the developer but not recorded in `docs/testing/`.
  - **Automated-test verified only (no recorded device observation):** revert, bookmarks, search, caption size and high contrast, offline reading and editing, sync, Full-Day mode, capture gaps and interruption alerts, the privacy screen, account deletion.
  - **Not verified:** TalkBack, system font scaling, Tamil, Telugu, Kannada and Malayalam rendering, OEM and battery behaviour, calls, long sessions, and any testing with deaf or hard-of-hearing users.
  - **Code-inspection verified:** no claim in this section rests on code inspection alone.
- **Demo setup:**
  - **Backends:** a local test backend in Docker Desktop on the Windows development machine. `inai-demo-backend` (fake provider) is on `127.0.0.1:8000` and `inai-sherpa-backend` (local Sherpa test model) on `127.0.0.1:8001`. Both share one PostgreSQL test database, `inai-demo-pg`.
  - **Phone:** one physical Android 13 phone over USB. It runs a debug build with the development-only test sign-in, switched on locally in `app/src/config.ts` and never committed. JavaScript comes from Metro on `127.0.0.1:8081`.
  - **Port forwarding:** `adb reverse` maps phone port 8000 to the Sherpa backend (8001), or to 8000 for the fake provider.
  - **Runbook and rehearsal:** `docs/demo/2026-12-04-demo-runbook.md`.
- **What can be demonstrated honestly:**
  - **Live English captions from the local test model:** interim captions marked as such, then finals with times. This is real speech recognition, but **experimental**:
    - English only;
    - trained on read US English (LibriSpeech);
    - not validated for Indian English or conversation;
    - known errors: "Inai" becomes "Inay", "unite" or "in e"; "hello" sometimes becomes "Hollow"; "today" once became "Torea".
  - **Spelling corrections:** whole-word, approved. `TO DAY`/`TO MORROW`/`TO NIGHT` become "today"/"tomorrow"/"tonight", and `HULLO`/`HALLO`/`HOLLO` become "hello". `HALLOW` is not mapped, and no approximation of "Inai" is guessed.
  - **Live captions with the fake provider:** the captions read `[fake transcript] ...` and are not speech recognition.
  - **The app's other features:**
    - consent notices;
    - Specific and Full-Day recording controls with visible state and haptics;
    - pause and resume;
    - capture-gap banners;
    - day-wise history;
    - editing with the original preserved, and revert;
    - bookmarks and offline search;
    - offline reading and editing with later sync;
    - caption size and high contrast;
    - the privacy screen;
    - account deletion.
- **What cannot be demonstrated:**
  - a production speech provider or any verified production language (the production catalog is empty);
  - Tamil, Telugu, Kannada, Malayalam or Hindi recognition;
  - sign-in with a real account;
  - a deployed backend;
  - iOS;
  - Play Store installation;
  - the formal device test results (not run).
- **What to say:** use the narration and limitations statement in the runbook. Never present the test model as production speech recognition, as validated for Indian English, or as multilingual. Never present fake-provider captions as speech recognition.
- **Readiness:**
  - ready for a clearly labelled functional demo with the experimental local English model and the fake provider;
  - one rehearsal on the demo setup is still required (checklist in the runbook);
  - the containers do not restart on their own, so after a reboot follow the runbook's startup order.

## 7. Speech recognition evaluation (2026-12-02)
- **Phone tests with the local Zipformer model:**
  - **Before the corrections:** "Hello" became "Hallo", "Today" became "To day", and "Hello Inai, how are you today" became "Hallow in e how are you to day".
  - **After the corrections:** "Hollow", "Torea", then "Today", and "Hello unite how are you today".
  - **Pipeline:** no capture gaps and no backend errors. Pause and resume opened new provider sessions correctly.
- **Offline analysis:** synthetic speech reproduced the errors, and the model's own sample decoded perfectly with the app's 200 ms chunks. The errors come from the model's training text (19th-century spellings) and its 502-token vocabulary, not from the app or the audio pipeline.
- **Nemotron, evaluated offline and not adopted:** `sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8`, on 20 synthetic clips with 200 ms chunks:

  | | Nemotron | Zipformer (with corrections) |
  |---|---|---|
  | Word error rate | 8.0% | 11.4% |
  | Errors outside the "Inai" clips | 0 | 0 |
  | "Inai" recognised | never | never |
  | Real-time factor | about 0.50 | about 0.08 |
  | Peak memory | about 960 MB | about 174 MB |
  | Final result after end of speech | about 232 ms | about 35 ms |

  Nemotron is about 6× the compute and 5.5× the memory. It is not in the repository or the demo. Zipformer remains the demo model.
- **After the freeze:** contextual biasing ("hotwords") for "Inai", and a consented test with Indian-English speakers before choosing any model.

## 8. Incident and data notes
- No production data exists. CI uses only synthetic text, synthetic audio, test-double tokens and throwaway keys.
- Raw audio is never stored. The replay buffer is memory-only and bounded. The emulator jobs check app storage for audio files.
- A leaked token cannot appear in server logs through URLs, because query strings are redacted from Uvicorn's logs. Proxies must be configured to do the same (T10.2).
- **2026-12-02, demo database:**
  - **Recovery:** the local demo database was recovered from a verified archive into a separate clone volume. The original data volume was preserved and only ever mounted read-only.
  - **Credentials:** the local demo database credential was rotated on 2026-12-02 as a precaution. No credentials are in the repository or the documentation.
