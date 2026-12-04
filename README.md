# Inai (இணை): live captions for deaf and hard-of-hearing people

**Making everyday conversations more accessible through real-time speech-to-text.**

Inai is an accessibility-first Android app that turns nearby speech into live captions. It is designed for deaf and hard-of-hearing people. It keeps a day-wise history of conversations that users can read, search and correct, with the original captions always preserved.

**Development timeline:** development of Inai began on 25 November 2026 as part of Kiroween 2026. The project evolved iteratively from its initial concept into a working Android demonstration. It builds on open-source components (React Native, FastAPI, PostgreSQL, sherpa-onnx and others), and not every planned feature is complete.

> **What the demo shows today.** Real speech recognition in the demo uses the **open-source sherpa-onnx streaming Zipformer English model**. It is **English only**, experimental, trained on read US English and not validated for Indian English, and it sometimes misrecognises words, including the name "Inai". Recognition of Tamil, Telugu, Kannada, Malayalam or Hindi is **not working yet**, and Inai does not translate sign language.

## Judge testing instructions

**Inai is free to test. No developer account, login or credentials are needed.**

- **Download the test build:** [Inai 1.0 demo test build (pre-release v1.0.0-demo)](https://github.com/Kaustubh-77/Inai/releases/tag/v1.0.0-demo). The file is `inai-1.0-demo-arm64-debug.apk`.
- **Follow the setup guide:** [`docs/demo/judge-local-setup.md`](docs/demo/judge-local-setup.md).

**Before you start, please note:**
- **You need your own computer and a compatible Android phone.** The phone must run Android 7.0 or later on 64-bit ARM (arm64-v8a), with USB debugging and a USB data cable.
- **The backend must run locally on your computer.** No Inai backend is hosted. The APK does **not** work on its own: it connects over USB (`adb reverse`) to the FastAPI and Sherpa speech-recognition backend that you start on your computer with the guide.
- **Setup takes about 30 to 90 minutes** for someone familiar with Docker, Python and `adb` (estimate). It has not yet been verified on a fresh machine. If a step fails, please open an issue in this repository.

## Features

### Implemented and tested

All items below are covered by automated tests in GitHub Actions. Items marked **[Phone]** were also observed by the developer in informal runs on one physical Android 13 phone with the local Sherpa backend (recorded in `docs/testing/android-device-test-plan.md`). Items marked **[Automated only]** have no recorded physical-device observation. The formal physical-device test plan has not been run, and no case in it has been passed.

- **Live captions [Phone]:** provisional text marked "Live", then confirmed captions with times.
- **Recording controls [Phone]:** explicit start, pause, resume and stop, with a visible recording state and a persistent notification.
- **Saved conversations [Phone]:** confirmed captions are saved as they arrive, and the transcript can be opened after stopping.
- **Day-wise History [Phone: History screen observed]:** conversations grouped by date, with message counts and timestamps.
- **Transcript editing [Phone: editing observed; revert [Automated only]]:** correct a caption and revert it at any time. The original text and the edited text are stored separately, and the database prevents the original from being overwritten.
- **Bookmarks and search [Automated only]** across saved transcripts.
- **Accessibility settings [Automated only]:** adjustable caption size and a high-contrast theme.
- **Offline use [Automated only]:** previously synchronised transcripts can be read, searched and edited without a connection. Edits are queued, synchronised later, and conflicts are shown to the user instead of being silently overwritten.

### Implemented but not fully verified

- **Full-Day mode** (automatic voice-activity segmentation plus manual "New conversation"): implemented and covered by automated tests, but not part of the manual phone test.
- **Capture gaps and interruption alerts:** interruptions and lost audio are shown in the transcript and signalled visually and with vibration. These are covered by automated tests but were not part of the manual phone test.
- **Screen-reader behaviour** (final captions announced, provisional captions not): covered by automated app tests, not audited on a device.
- **Privacy screen and account deletion:** implemented and tested in CI, including on an emulator.
- **Split, merge, export and per-conversation delete:** server APIs exist, but there are no app screens yet.
- **Firebase Authentication:** token verification is implemented on the server, but sign-in is not integrated in the app. The demo uses a development-only test sign-in.
- **Production speech provider:** a Sarvam AI adapter exists with mocked tests only. It is disabled until its data-handling terms are verified.
- **iOS:** deferred. The Swift sources have not been built or tested.

### Future plans and vision

- Verified streaming recognition for Tamil, Telugu, Kannada, Malayalam, Hindi and English through a production provider. A language is offered only after it is verified.
- Real sign-in, a hosted backend and a store release.
- iOS support.
- Usability and caption-readability testing with deaf and hard-of-hearing participants.

**Vision:** a more inclusive world where language and hearing barriers don't limit everyday communication.

## How it works

| Layer | Technology | Responsibility |
|---|---|---|
| Android audio engine | Kotlin | Microphone capture, voice activity detection, chunking, a bounded in-memory replay buffer, and WebSocket streaming with reconnect. Raw audio never reaches JavaScript. |
| App | React Native + TypeScript | Screens, recording state, captions, History, editing, accessibility settings. |
| Local store | SQLite with SQLCipher | Encrypted offline copy of synchronised transcripts and queued edits. The key is held by the Android Keystore. |
| Backend | Python + FastAPI | Authentication, streaming sessions, transcript persistence, timestamps, sync. |
| Database | PostgreSQL 16 | Server source of truth. Original and edited text are separate columns, with the original protected by a trigger. |
| Speech recognition | Provider-neutral adapter | The demo uses sherpa-onnx 2.0.3 with `sherpa-onnx-streaming-zipformer-en-2023-06-26`, pinned and checksum-verified, running on the backend computer's CPU. |

## Privacy

- Recording starts only after an explicit user action, and its state is always visible.
- Audio is processed transiently in memory and is never stored, on the phone or on the server.
- Only transcript text is stored. Original captions and user corrections are kept separately.
- In the demo, recognition runs on the backend computer itself, so audio never leaves that machine. Real audio is not sent to any third-party speech provider until its retention and training policy has been verified.
- The phone's local store is encrypted and excluded from backups.

## Try the demo (local backend required)

The Android demo **requires a locally running backend**. No Inai backend is hosted, and the app is not independently usable without one. The phone connects to the backend on your computer over USB using `adb reverse`.

**What testing involves:**
- **Your own hardware:** a computer that can run Docker and Python 3.11, and an Android phone.
- **Phone requirements:** Android 7.0 or later on a 64-bit ARM (arm64-v8a) device, with USB debugging enabled and a USB data cable. Testing so far has been on one Android 13 phone.
- **Time:** about 30 to 90 minutes of setup for someone familiar with these tools (estimate).
- **No accounts or credentials:** you need nothing from the maintainers' machines, network or accounts. The app's development test sign-in is automatic. The database password is one you choose, and the speech model is a public download.
- **Not yet verified:** the setup has not been verified on a fresh machine. If a step fails, please open an issue in this repository.

**The test build (APK):** published as the pre-release [v1.0.0-demo](https://github.com/Kaustubh-77/Inai/releases/tag/v1.0.0-demo):
- package `com.inai`, version 1.0, arm64-v8a, about 71.3 MB;
- SHA-256 `BACB323EFC396FE2E6F30D581A196B431DE286753A029D884F44D510E35D3EB8`.

It is a debug build signed with the standard Android debug key. Its JavaScript is embedded, so Metro is not needed.

**Relationship between the APK and the source:** the public source is this repository at tag `v1.0.0-demo`. The published APK was built from that source **plus two local development overrides in `app/src/config.ts` that are not committed**: `DEV_TARGET = 'device'` and `devTestBackendAuth: true`. The committed defaults at the tag are `'emulator'` and `false`. Building directly from the tag, without the two overrides, does not reproduce the published demo's configuration, and that build will not sign in to the test server. This project does not claim an exact, reproducible source-to-binary build. A self-built APK is signed with the builder's own debug key, so its checksum will differ. The two overrides are described in [`docs/demo/local-demo-build-overrides.md`](docs/demo/local-demo-build-overrides.md).

**Judges:** follow [`docs/demo/judge-local-setup.md`](docs/demo/judge-local-setup.md) to run the complete app on your own computer and Android phone. It covers:
- prerequisites;
- PostgreSQL;
- the pinned Sherpa model with checksums;
- starting the backend;
- installing the APK;
- `adb reverse`;
- a test checklist, troubleshooting, and keeping your data between restarts.

**About `fake_stream_server.py`:** the demo backend is started with the repository's test server, `backend/tests/e2e/fake_stream_server.py`. Despite the file name, with `--provider sherpa` it runs the real FastAPI application with **actual sherpa-onnx speech recognition**. The name comes from its other mode, `--provider fake`, which returns clearly marked placeholder text for automated tests. The test server accepts development test tokens only and listens on loopback, so it must never be exposed to a network.

**Developers:** the maintainers' setup is in `docs/demo/2026-12-04-demo-runbook.md`. It covers Docker containers, the Sherpa and fallback backends, `adb reverse` mappings, Metro and health checks. The toolchain is described in `docs/setup/toolchain-and-local-setup.md`.

**Current limitations of the demo setup:**
- No Dockerfile or Compose file is committed.
- Model download is a documented manual step, not a script.
- Sign-in is development-only.
- The demo has been tested on one Android 13 phone. The formal physical-device test plan has not been run.

## Development status

Inai is an Android-first MVP and is **not production-ready**. Automated checks run in GitHub Actions:
- the backend suite on PostgreSQL;
- app type checks, lint and tests;
- Android JVM and end-to-end transport tests;
- emulator runs of the encrypted store, privacy screen and an end-to-end recording path;
- signed release-build and cold-start checks.

Current status, evidence and open blockers are in `docs/handover.md` and `docs/progress.md`.

## How Kiro was used

- **Steering:** five steering files in `.kiro/steering/` record the product decisions, architecture, coding standards, platform constraints, and privacy and accessibility rules. They acted as standing rules throughout development, for example "raw audio never crosses into JavaScript", "original transcript text is immutable", and "no language is offered until it is verified".
- **Specs:** `.kiro/specs/inai-mvp/` holds the requirements (FR-01 onwards), the design (architecture, native engine, WebSocket protocol, database schema, sync, recovery, security) and the implementation tasks (milestones with task IDs and "done when" criteria). A set of amendments (A1-A14), approved by the project owner on 2026-11-25, is marked inline where it changed the spec.
- **Implementation assistance:** development followed a 16-prompt roadmap mapped to the spec's milestones and tasks, recorded with its evidence in `docs/progress.md`. Kiro agent sessions implemented and tested the work prompt by prompt, and the project owner reviewed and approved each step.
- **Workflow:** changes were checked by GitHub Actions before being recorded as verified. Read-only audits preceded consequential changes, such as licensing, branding, branch updates, CI failure analysis and hosting feasibility. Approved decisions were then written back into the steering and spec files.
- **Not used:** no Kiro hooks, MCP configuration or custom agents are committed to this repository.

## License

The source code in this repository is licensed under the GNU General Public License v3.0. See `LICENSE`.

The Inai name, the Inai logo and the branding artwork derived from it are excluded from the GPL-3.0 source-code license grant. The logo is AI-generated (owner-confirmed). Its usage terms and ownership have not been verified, and this repository grants no license to it. The affected files are listed in `docs/legal/branding-artwork.md`. Anyone redistributing a build should replace them with their own artwork.

Third-party components keep their own licenses. See `THIRD_PARTY_NOTICES.md` and `docs/legal/third-party-licenses.md`.
