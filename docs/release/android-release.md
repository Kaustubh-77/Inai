# Android release build (Prompt 15)

Android-first; iOS is deferred. Nothing here authorises a release, a store upload or a deployment. Each of those needs the owner's separate approval.

## Environments
| | dev | staging | production |
|---|---|---|---|
| Build | `assembleDebug` | `assembleRelease -PinaiEnvironment=staging` | `assembleRelease -PinaiEnvironment=production` |
| Application ID | `com.inai` (debug-signed) | `com.inai.staging` | `com.inai` |
| Launcher label | Inai | Inai Staging | Inai |
| Version name | `inaiVersionName` | `inaiVersionName` + `-staging` | `inaiVersionName` |
| Endpoints | Local backend (`src/config.ts`) | `inaiApiBaseUrl`, `inaiStreamUrl` | `inaiApiBaseUrl`, `inaiStreamUrl` |
| Cleartext | Only `localhost`, `127.0.0.1`, `10.0.2.2` | None | None |
| Backend `INAI_ENV` | `dev` | `staging` | `production` |

Separation rules:
- A release build has no default environment. `validateInaiReleaseConfig` fails unless `inaiEnvironment` is `staging` or `production` and both endpoints are absolute `https://` and `wss://` URLs on the same host, with no credentials, query or fragment, and no loopback or emulator host.
- Staging installs next to production under its own application ID, so it has its own local store, Keystore key and settings. Data cannot cross between them on a device.
- The app reads endpoints only from the build (`InaiBuildInfo` native constants) and checks them again at start-up. If anything is missing or invalid it uses `https://api.invalid` (a reserved domain that never resolves), so it fails closed instead of reaching the wrong backend.
- Each environment needs its own backend deployment, database, Firebase project and ASR credentials. Staging never uses production credentials or real user data. The backend refuses the fake ASR provider and the Firebase Auth emulator outside `INAI_ENV=dev`.
- Live Sarvam processing stays disabled. The adapter refuses to start without the data-terms flag and a key, and enabling it needs separate approval and verified data terms.

## Signing
Release builds are never signed with the debug key.
- The upload key comes from environment variables (`INAI_UPLOAD_STORE_FILE`, `INAI_UPLOAD_STORE_PASSWORD`, `INAI_UPLOAD_KEY_ALIAS`, `INAI_UPLOAD_KEY_PASSWORD`) or the user-level `~/.gradle/gradle.properties` (`inaiUploadStoreFile` and so on). Never put them in the repository or on the command line, where they can show up in process listings and shell history. `app/.gitignore` excludes `*.jks`, `*.p12`, `*.pfx`, `*.pem`, `keystore.properties` and `upload-key*`.
- `validateInaiReleaseSigning` runs before `packageRelease` and `bundleRelease`. It fails if the key is missing, if the keystore is `debug.keystore`, if the alias is `androiddebugkey`, or if the certificate subject is an Android debug certificate.
- Intended model: Google Play App Signing, with Google holding the app signing key and the team holding only an upload key. **Not set up yet**: no Play Console app, no real upload key, no custody or rotation procedure. Decide who generates and holds the upload key (an offline or hardware-backed store, with at least two custodians) before the first upload.
- CI signs with a throwaway key generated per run (`CN=Inai CI throwaway (not for distribution)`, valid for one day). It proves the signing path only and must never be distributed.

## Build commands
```bash
cd app/android
# Upload key from the environment (example: a CI secret store or a local shell session)
export INAI_UPLOAD_STORE_FILE=/secure/path/upload.p12 INAI_UPLOAD_KEY_ALIAS=upload
export INAI_UPLOAD_STORE_PASSWORD=... INAI_UPLOAD_KEY_PASSWORD=...
./gradlew :app:bundleRelease -PinaiEnvironment=staging \
  -PinaiApiBaseUrl=https://<staging host> -PinaiStreamUrl=wss://<staging host>/v1/stream \
  -PinaiVersionCode=<increasing integer> -PinaiVersionName=<x.y.z>
```
Use `bundleRelease` (AAB) for Play and `assembleRelease` (APK) for direct installs and the CI checks. CI builds x86_64 only, to run on the emulator; distribution builds include every ABI in `reactNativeArchitectures`.

## What is verified, and how
| Check | Where | Evidence |
|---|---|---|
| Release refused without an environment, with a cleartext endpoint, without the upload key, or with the debug key; guards wired into `assembleRelease` | CI step "Release guards refuse unsafe builds"; also run locally | Locally 2026-12-01: each case refused with its own message |
| Signed staging release builds with dependency verification enforced | CI; locally (arm64-v8a, Windows) | Local build succeeded |
| APK signer is not the debug certificate (and is the expected key); package, label, not debuggable; exact permission set; exported components; backups off; cleartext off; network security config with system CAs only and no domain exceptions; no self-test code in the bundle; endpoint built in; no audio files | `.github/scripts/check_release_apk.py` (CI and local) | Local: all checks passed on the staging APK. A debug APK used as a negative control failed the signer, debuggable, permission, cleartext and network-config checks |
| Release APK installs, starts, stays up for 15 s, is installed without the `DEBUGGABLE` package flag, and refuses backup | Emulator, CI section 8 of `android_store_selftest.sh` | Passed in CI run 46593937090. The package flags from `dumpsys package` are the assertion; `run-as` output is logged for information only. Since T10.0 the launch check is process-scoped (`release_launch.sh`) |
| Release cold-start stress: 3 emulator boots × 20 cold starts, each requiring the same live process after 10 s, no exit-info record or crash-buffer entry for it, and the main window shown; plus an activity-recreation check (system font size change and back) per shard and in the smoke test | CI job `android-release-cold-start` (T10.0) | Passed in run 46643465078 (commit `f5ef652`): 60/60 cold starts and 4/4 recreation checks. The recreation check failed as expected without the fix (run 46640532656, commit `6db8ff7`). Emulator only; physical-device cases R4 and R7 are outstanding |
| Release JS configuration fails closed | Jest `__tests__/config.test.ts` | 19 tests pass |

Emulator results are not evidence for physical devices. See `docs/testing/android-device-test-plan.md` (cases R1 to R6).

## Reviewed release manifest
- Permissions (exact): `INTERNET`, `ACCESS_NETWORK_STATE`, `RECORD_AUDIO`, `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_MICROPHONE`, `POST_NOTIFICATIONS`, `VIBRATE`, and AndroidX's signature-level `<package>.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION`. Debug builds also have `SYSTEM_ALERT_WINDOW` and `ACCESS_LOCAL_NETWORK` from React Native's developer tools; the release does not.
- Exported: `MainActivity` (launcher) and AndroidX `ProfileInstallReceiver`, which callers can reach only with the system `DUMP` permission. `RecordingService` is not exported and declares `foregroundServiceType="microphone"`.
- `allowBackup=false`, `fullBackupContent=false`, data extraction rules exclude every domain, `usesCleartextTraffic=false`, and the network security config trusts only system CAs, so user-installed CAs cannot intercept traffic.

## Before any distribution (not done)
Tracked as tasks T10.1 to T10.8 in `.kiro/specs/inai-mvp/tasks.md` (Milestone 10); full context in `docs/audits/prompt15-android-release.md` and `docs/handover.md`. In short:
1. Firebase Authentication in the app (release builds currently have no sign-in).
2. Staging and production backends deployed, with proxy limits per client IP and no query strings in access logs.
3. Real upload key and Play App Signing set up, with key custody documented.
4. Third-party notices shipped in the app (`docs/legal/third-party-licenses.md`, L1).
5. Legal and privacy review, ASR provider data terms, and Play declarations (foreground service, data safety).
6. Physical-device test plan run.
7. Decide on R8 minification (currently off): it shrinks the app but needs keep rules for React Native, op-sqlite and the native modules, and a full device retest.
