# Inai - AI-Powered Communication assistant for Deaf people


# INAI (இணை).

**Making everyday conversations more accessible through real-time speech-to-text.**

Inai is an accessibility-first mobile application designed to help deaf and hard-of-hearing individuals understand spoken conversations through live transcription.

## Key Features

- **Real-time transcription:** Convert speech into readable text.
- **Multilingual support:** Targeting Tamil, Telugu, Kannada, Malayalam, Hindi, and English. A language is offered only after its streaming support is verified.
- **Conversation management:** Start, pause, resume, split, merge, and organize conversations.
- **Daily history:** Access conversations organized by date, with individual timestamps.
- **Hybrid full-day mode:** Combine automatic voice activity detection (VAD) with manual recording controls.
- **Transcript corrections:** Edit text without losing the original, and revert at any time.
- **Offline access:** Read, search, and edit previously synchronised transcripts offline, with edits synchronised later.
- **Honest capture gaps:** Interruptions and lost audio are shown in the transcript instead of being hidden.
- **Accessibility:** Adjustable text size, high contrast, and screen-reader support.

This list is the MVP scope. Not all of it is available yet: split, merge, export and delete have server APIs but no app screens, no language is verified for a production speech provider (the production language catalog is empty), and app sign-in is not integrated. Real speech recognition exists only as an **experimental, English-only local test model** on the development test server (see Development Status). `docs/handover.md` lists what is implemented, verified and untested.

## Technology Stack

| Component | Technology |
|---|---|
| Mobile | React Native + TypeScript |
| Android audio engine | Kotlin |
| iOS audio engine | Swift (deferred: Android-first; not built or verified) |
| Local storage | SQLite with SQLCipher (offline transcripts and pending edits) |
| Authentication | Firebase Authentication, verified server-side (app sign-in not yet integrated) |
| Backend | Python + FastAPI |
| Database | PostgreSQL |
| Real-time communication | WebSockets |
| Speech recognition | Streaming ASR provider (not yet selected; Sarvam AI is the first candidate under evaluation and is disabled). For development and demos only: a local open-source test model (sherpa-onnx with a streaming Zipformer English model) on the test server |

## Architecture

Inai uses native audio engines on Android and iOS. Each engine owns audio capture, voice activity detection, chunking and streaming to the backend, so raw audio never passes through JavaScript. React Native handles the user interface, session presentation and transcript events. A FastAPI backend handles real-time communication, speech recognition integration, and transcript management.

## Privacy First

- Audio is processed transiently and not stored by default, including on the device.
- Transcripts are stored as text. Original text and user edits are kept separately.
- Recording requires explicit user action.
- Users remain in control of recording and their saved conversations. Account deletion is in the app; export and per-conversation deletion are server APIs without app screens yet.
- Real user audio is not sent to any speech provider until its retention and training policy has been verified. The experimental local test model runs on the test server itself, so no audio leaves that machine.

## Development Status

Android-first MVP, implemented through the 16-prompt roadmap and verified in GitHub Actions (backend suite on PostgreSQL, app checks, Android JVM and end-to-end transport tests, emulator runs of the encrypted store, privacy screen, signed release build and an end-to-end recording path). It is **not production-ready**. Release builds cannot sign in yet (Firebase Authentication is not integrated in the app), no backend is deployed, no language is verified for a production speech provider (Sarvam AI is a candidate only and is disabled), the formal physical-device test plan has not been run, and iOS is deferred.

Development demo (2026-12-02): on one physical Android phone, with a debug build, development-only test sign-in and a local test backend in Docker Desktop, the app shows live captions from either the fake provider or an **experimental local English test model** (sherpa-onnx, streaming Zipformer). That model is English only, was trained on read US English, and is **not validated for Indian English**. It misrecognises the product name "Inai" and sometimes everyday words. It is not a production provider, and no language is offered in the production catalog. These are informal demo runs, not completed device test cases. Details: `docs/handover.md` section 6 and `docs/demo/2026-12-04-demo-runbook.md`.

Current status, evidence and open blockers: `docs/handover.md` and `docs/progress.md`. Requirements, design and tasks: `.kiro/specs/inai-mvp/`.

## Demo architecture

The current demo runs entirely on one development computer and one USB-connected Android phone.

| Part | What runs | Where |
|---|---|---|
| Android app | Debug build of the React Native app with the native Kotlin audio engine (capture, voice activity detection, chunking, WebSocket streaming). Raw audio never reaches JavaScript. | Physical Android phone |
| JavaScript bundle | Metro, the React Native development server | Development computer, port 8081 |
| Backend | The FastAPI app, started by the repository's test server (`backend/tests/e2e/fake_stream_server.py`) with a test-only token verifier | Docker Linux containers on the development computer |
| Speech recognition | sherpa-onnx 2.0.3 with the streaming Zipformer English model `sherpa-onnx-streaming-zipformer-en-2023-06-26`, pinned and checksum-verified, running on the computer's CPU | Backend container, port 8001 |
| Fallback | The same backend with the fake provider, which returns marked placeholder text and is not speech recognition | Backend container, port 8000 |
| Database | PostgreSQL 16, shared by both backend containers, with no published port | Docker container |
| Connectivity | `adb reverse` over USB. The app always calls port 8000 on the phone. Mapping it to 8001 selects Sherpa; mapping it to 8000 selects the fake provider. | USB cable |

Audio is sent only to the backend on the development computer, is not stored, and never leaves that machine. Transcript text is stored in the local PostgreSQL database.

**The demo is not independently accessible.** It needs the development computer running Docker and Metro, and a phone connected over USB with `adb reverse`. No backend is hosted, the app uses a development-only test sign-in, and there is no published APK. Someone without this setup cannot use the app. The demo video shows the working setup.

## Running the demo (local backend required)

### Prerequisites

- **Computer:** x86_64, able to run Docker Linux containers, with about 4 GB of RAM or more available to Docker (the idle stack used about 0.4 GB).
- **Phone:** Android 7.0 or later (tested on Android 13), USB debugging enabled, and a USB data cable.
- **Software:** Git, Docker Desktop or Docker Engine, Node.js and npm, a JDK, and the Android SDK with platform-tools (`adb`), NDK 27.1 and build tools 37. See `docs/setup/toolchain-and-local-setup.md`.
- **Backend environment (inside the container):** Python 3.11 with `uv sync --extra sherpa`, PostgreSQL 16, and the Zipformer model at the revision pinned in `backend/src/inai_backend/asr/sherpa.py`, with `INAI_SHERPA_MODEL_DIR` pointing to it.
- **Room:** a quiet room where only people who have agreed to be recorded speak.

### Quick start

Once the containers exist (see the limitations below), the startup order, port mappings and health checks are in `docs/demo/2026-12-04-demo-runbook.md`:

1. Clone the repository and run `npm ci` in `app/`.
2. Start Docker, then PostgreSQL (wait until it is healthy), then the backends (each logs `READY`).
3. Connect the phone and map the ports: `adb reverse tcp:8000 tcp:8001`, `adb reverse tcp:8001 tcp:8001`, `adb reverse tcp:8081 tcp:8081`.
4. Start Metro from `app/`: `npm start -- --host 127.0.0.1`.
5. Install the debug build from `app/android`: `gradlew :app:assembleDebug -PreactNativeArchitectures=arm64-v8a`. The development-only test sign-in is switched on locally in the app configuration and must never be committed.
6. Open the app. The recording language must read "English (open-source test model)", which confirms the phone is routed to Sherpa.

## Reproducibility limitations

- **No container definitions are committed.** There is no Dockerfile or Compose file. The demo containers were created by hand on the development machine, and the runbook assumes they already exist.
- **Model download is not automated.** No tracked script fetches the Zipformer model. It must be downloaded from Hugging Face at the pinned revision. The backend refuses to load it unless the files match the published checksums.
- **The backend is the test server.** It accepts test tokens only and binds to loopback by default. Run `--host 0.0.0.0` only inside a container whose port is published on `127.0.0.1`, and never expose it beyond the machine.
- **Development-only sign-in.** Real sign-in (Firebase Authentication) is not integrated in the app, so release builds cannot sign in.
- **One device and one machine.** The demo has been run informally on one Android 13 phone. The formal physical-device test plan has not been run.

## How Kiro was used

- **Steering:** five steering files in `.kiro/steering/` record the product decisions, architecture, coding standards, platform constraints, and privacy and accessibility rules. They acted as standing rules throughout development, for example "raw audio never crosses into JavaScript", "original transcript text is immutable", and "no language is offered until it is verified".
- **Specs:** `.kiro/specs/inai-mvp/` holds the requirements (FR-01 onwards), the design (architecture, native engine, WebSocket protocol, database schema, sync, recovery, security) and the implementation tasks (milestones with task IDs and "done when" criteria). A set of amendments (A1-A14), approved by the project owner on 2026-11-25, is marked inline where it changed the spec.
- **Implementation assistance:** development followed a 16-prompt roadmap mapped to the spec's milestones and tasks, recorded with its evidence in `docs/progress.md`. Kiro agent sessions implemented and tested the work prompt by prompt, and the project owner reviewed and approved each step.
- **Workflow:** changes were checked by GitHub Actions (backend suite on PostgreSQL, app checks, Android JVM and end-to-end tests, emulator and release-build checks) before being recorded as verified. Read-only audits preceded consequential changes, such as licensing, branding, branch updates, CI failure analysis and hosting feasibility. Approved decisions were then written back into the steering and spec files.
- **Not used:** no Kiro hooks, MCP configuration or custom agents are committed to this repository.


**Vision:** Building a more inclusive world where language and hearing barriers don't limit everyday communication.

## License

The source code in this repository is licensed under the GNU General Public License v3.0. See `LICENSE`.

The Inai name, the Inai logo and the branding artwork derived from it are excluded from the GPL-3.0 source-code license grant. They have a separate rights status, which is pending confirmation, and this repository grants no license to them. The affected files are listed in `docs/legal/branding-artwork.md`. Anyone redistributing a build should replace them with their own artwork.

Third-party components keep their own licenses. See `THIRD_PARTY_NOTICES.md` and `docs/legal/third-party-licenses.md`.