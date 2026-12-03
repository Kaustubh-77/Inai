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


**Vision:** Building a more inclusive world where language and hearing barriers don't limit everyday communication.

## License

The source code in this repository is licensed under the GNU General Public License v3.0. See `LICENSE`.

The Inai name, the Inai logo and the branding artwork derived from it are excluded from the GPL-3.0 source-code license grant. They have a separate rights status, which is pending confirmation, and this repository grants no license to them. The affected files are listed in `docs/legal/branding-artwork.md`. Anyone redistributing a build should replace them with their own artwork.

Third-party components keep their own licenses. See `THIRD_PARTY_NOTICES.md` and `docs/legal/third-party-licenses.md`.