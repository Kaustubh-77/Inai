# Live transcription end to end (Prompt 11 / T5.2), without a real provider

Status: **automated parts verified in CI; device run not yet performed.** Do not mark the device steps passed without running them on a physical phone and recording the device, OS version, build and date.

## What is verified automatically
- Android `StreamClient` + OkHttp against the real FastAPI backend with the fake ASR provider (`BackendEndToEndTest`, run by `integration-ci`): auth, streaming, finals persisted once, dropped connection and resume, gap report, expiry with a continuing stream, one-active-stream rejection, stop.
- Backend streaming, rotation and the Sarvam adapter (mock server only).
- App: partial and final captions, timestamps, approximate-time labels, active language, gaps, interruption alerts, and the route to the saved transcript (Jest with a fake engine).

## Device procedure (Android, physical phone)
No real speech provider is involved: the backend uses the fake provider, which returns marked placeholder text. Captured audio goes only to the local test backend and is not stored.

1. Start PostgreSQL, then the loopback test backend on the development machine: `python -m tests.e2e.fake_stream_server --port 8000 --grace 30` (from `backend/`, with `INAI_TEST_DATABASE_URL` set). On this Windows machine, Application Control blocks the backend's database driver, so run this step on a machine or CI-like environment where it is allowed.
2. Connect the phone with USB debugging, then run `adb reverse tcp:8000 tcp:8000`.
3. In `app/src/config.ts`, for this local build only: set `DEV_TARGET = 'device'` and `devTestBackendAuth: true`. Never commit these values.
4. `cd app && npm start`, then `npm run android`.
5. Go through onboarding and consent, choose English (the only test-catalog language), and start a conversation.
6. Speak and check:
   - the recording state, notification and microphone indicator
   - live "Live" partials, then finals with times
   - the "Captions in English" label
   - after Stop, "View saved transcript" opens the conversation with the same finals
7. Repeat with airplane mode on for 10 s, then off. Expected: "Reconnecting. Still listening.", then the captions continue. Turn it on for longer than the grace window: the interruption is shown and a new stream continues the same conversation.
8. Record the results in `docs/testing/android-device-test-plan.md` (device matrix).

## Not possible yet
- Real transcription: needs Sarvam's written data terms (retention, logging, training, processing location), owner approval of live use, an API key on the server, and a verified catalog entry for each language.
- iOS: needs macOS and Xcode (Prompt 7).
- Firebase sign-in: needs a Firebase project. The development-only test auth is the stand-in.
