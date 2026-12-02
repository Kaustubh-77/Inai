# Live transcription end to end (Prompt 11 / T5.2)

Status: **automated parts verified in CI. Informal physical-phone demo runs were done on 2026-12-01, 2026-12-02 and 2026-12-03** (fake provider and the local Sherpa test model; on 2026-12-03 with the Sherpa model on the branded build, see `docs/testing/android-device-test-plan.md`). The formal device steps below have not been recorded as passed. Do not mark them passed without running them on a physical phone and recording the device, OS version, build and date.

## What is verified automatically
- Android `StreamClient` + OkHttp against the real FastAPI backend with the fake ASR provider (`BackendEndToEndTest`, run by `integration-ci`): auth, streaming, finals persisted once, dropped connection and resume, gap report, expiry with a continuing stream, one-active-stream rejection, stop.
- Backend streaming, rotation and the Sarvam adapter (mock server only).
- App: partial and final captions, timestamps, approximate-time labels, active language, gaps, interruption alerts, and the route to the saved transcript (Jest with a fake engine).

## Docker-based setup on this Windows machine (2026-12-02)
Application Control blocks the backend's Python on Windows, so steps 1 and 2 below run in Docker Desktop. Python then runs inside Linux containers, and nothing on Windows is changed or bypassed. The full procedure is in `docs/demo/2026-12-04-demo-runbook.md`. In short:
- **`inai-demo-pg`:** PostgreSQL 16, with no published port.
- **`inai-demo-backend`:** the test server with the fake provider, on `127.0.0.1:8000`.
- **`inai-sherpa-backend`:** the same test server with `--provider sherpa`, on `127.0.0.1:8001`.

Both test servers attach to one existing test schema with `--reuse-schema`, so recordings from either one appear in the same History.

**Choosing the backend.** The app always calls port 8000 on the phone:
- `adb reverse tcp:8000 tcp:8001` sends it to the local Sherpa test model;
- `adb reverse tcp:8000 tcp:8000` sends it to the fake provider.

**The local Sherpa test model** is sherpa-onnx with the streaming Zipformer English model (`sherpa-onnx-streaming-zipformer-en-2023-06-26`):
- **How it runs:** pinned and checksum-verified, on the test server's CPU. No audio leaves the machine and none is stored.
- **What it is:** experimental, English only, and not validated for Indian English.
- **Known errors:** it misrecognises "Inai" and sometimes everyday words. The approved whole-word spelling corrections are listed in `docs/handover.md` section 6.
- **Catalog:** it appears in the app as "English (open-source test model)". It is not in the production catalog.

## Device procedure (Android, physical phone)
With the fake provider, the backend returns marked placeholder text. With the local Sherpa test model, it returns real but experimental English recognition. In both cases captured audio goes only to the local test backend and is not stored.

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
- Production transcription: needs Sarvam's written data terms (retention, logging, training, processing location), owner approval of live use, an API key on the server, and a verified catalog entry for each language. The local Sherpa test model does not change this. It is a development and demo stand-in, English only, and not offered in the production catalog.
- Tamil, Telugu, Kannada, Malayalam and Hindi recognition: no provider or model is verified for them.
- iOS: needs macOS and Xcode (Prompt 7).
- Firebase sign-in: needs a Firebase project. The development-only test auth is the stand-in.
