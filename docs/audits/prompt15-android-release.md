# Prompt 15: Android release preparation

Date: 2026-12-01. Branch `m1/backend-conversation-vertical-slice`. Android-first; iOS deferred. Builds on the Prompt 14 audit (`prompt14-privacy-security-accessibility.md`); its S-numbers are used here. Committed and pushed with approval (`487cf59`, `5395435`, plus a documentation correction); nothing was merged, released or deployed.

Status words: **Fixed (local)** means changed and verified on this machine; **Fixed (CI-verified)** means changed and verified in GitHub Actions run 46593937090 (commit `5395435`); **Open** and **Accepted** are documented residual risks.

## Findings and changes
| # | Item | Status | Change and evidence |
|---|---|---|---|
| S18 | Release builds signed with the debug key | Fixed (local); CI-verified | Upload key from environment variables or user-level Gradle properties only. `validateInaiReleaseSigning` refuses a missing key, `debug.keystore`, the `androiddebugkey` alias and any `CN=Android Debug` certificate (a renamed copy of the debug key was refused locally). With no key, AGP gets no signing config, so the build can never fall back to the debug key. A real upload key and Play App Signing are **not** set up (R-B3) |
| E1 | No staging configuration; release endpoints hard-coded to `api.invalid` | Fixed (local) | `inaiEnvironment` (staging or production, no default for release), validated `inaiApiBaseUrl` and `inaiStreamUrl`, staging application ID `com.inai.staging` and label "Inai Staging". Endpoints reach JS through the new `InaiBuildInfo` native module and are re-validated; the app fails closed to `.invalid` endpoints. Jest `config.test.ts` (19 tests) |
| N1 | No network security config (relied on `usesCleartextTraffic` only) | Fixed (local) | Release: no cleartext, system CAs only. Debug overlay: cleartext only to `localhost`, `127.0.0.1` and `10.0.2.2`. Checked inside the built APK |
| M1 | Release manifest verified by two greps only | Fixed (local); CI-verified | `check_release_apk.py` checks the signed APK and merged manifest: signer, package, label, debuggable, the exact permission set, exported components and their protection, backup and cleartext attributes, the packaged network config, no self-test code, endpoint built in, no audio files. Passed on the local staging APK; a debug APK used as a negative control failed it |
| M2 | No runtime check of a release build | Added; CI-verified (run 46593937090) | Emulator section 8: install, launch, no crash within 15 s, process and window present, package installed without the `DEBUGGABLE` flag (`dumpsys package`: `flags=[ HAS_CODE ALLOW_CLEAR_USER_DATA ]`), backup refused. The first CI run (46591302261) asserted on `run-as` output and failed; the output was not captured, so the cause is unknown. In the passing run `run-as` refused the package (`package not debuggable`) with `ro.debuggable=1`. The package flags are now the assertion and `run-as` output is logged for information |
| S9 | No WebSocket connection or event limits | Fixed in the app (CI-verified); **Open** at the deployment | `streaming/limits.py`: unauthenticated sockets per process, authenticated sockets per user, new connections per user per minute, control messages and audio frames/bytes per socket (token buckets). Over a limit the socket closes with `rate_limited` (4029), which the client already retries slowly; a recording becomes `reconnect_pending` and stays resumable. Unit tests pass locally (11); end-to-end tests `test_stream_limits_api.py` run in CI only. **Still open:** defaults are not measured; limits are per process; per-IP limits before authentication must be set at the proxy (R-B2) |
| S16 | `Idempotency-Key` reuse across operations silently skipped the second one | Fixed (CI-verified) | Migration 0004 adds `processed_operations.operation` (operation name and target IDs, never content). Reuse for a different operation or target returns 422 `idempotency_key_reused` and changes nothing; a concurrent first use is caught at insert and rolls back. Pre-0004 rows behave as before until pruned. Tests `test_idempotency.py` (CI only). **Residual:** the request body is not part of the binding (documented in `backend/README.md`) |
| S17 | Search terms in query strings could reach access logs | Fixed in the app (local unit tests); **Open** at the deployment | `log_redaction.py` redacts query strings from Uvicorn's access log and WebSocket connection lines (tested against Uvicorn's own format strings). Proxy, load-balancer and platform logs must be configured separately (R-B2) |
| S14 | REST routes do not check token revocation | **Accepted, unchanged** | A revoked or disabled user keeps REST access for at most the ID-token lifetime (1 hour). WebSocket auth, re-auth and account deletion check revocation. Revisit before launch |
| C1 | GitHub Actions on Node 20 (deprecated) and floating major tags | Fixed (CI-verified) | Every action pinned to a full commit SHA with its version: checkout v7.0.1, setup-node v7.1.0, setup-java v6.3.0, upload-artifact v7.0.2, setup-uv v10.4.0 (all `node24`), emulator runner v2.38.0. Breaking changes reviewed: none affect these workflows (no `pull_request_target`, no artifact downloads, no custom uv manifest, explicit npm caching) |
| L | Licence review | Done for the Android release; obligations open | `docs/legal/third-party-licenses.md`: 148 components, all MIT, Apache-2.0 or BSD-3-Clause; no copyleft. Notices are not shipped yet (L1, blocker) |
| K1 | Upload-key files not ignored by Git | Fixed (local) | `*.jks`, `*.p12`, `*.pfx`, `*.pem`, `keystore.properties`, `upload-key*` ignored; no tracked file matches |

## Release blockers (unchanged by this prompt unless stated)
- **R-B1 Sign-in:** release builds use `UnconfiguredAuthService`; Firebase Authentication is not integrated in the app, and there are no Firebase projects per environment. No one can sign in to a release build.
- **R-B2 Deployment:** no staging or production backend exists (cloud vendor and region undecided). The deployment must add per-IP connection and request limits, Uvicorn `--ws-max-size`, TLS, and access logs without query strings at every proxy.
- **R-B3 Signing custody:** no real upload key, Play Console app or Play App Signing enrolment; key custody and rotation are undocumented.
- **R-B4 Notices:** third-party notices are not shipped in the app (L1).
- **R-B5 Legal and provider terms:** jurisdiction-specific privacy review (including India's data protection law and bystander consent) before real-user streaming; ASR provider retention, training and residency terms verified; live Sarvam processing stays disabled without separate approval.
- **R-B6 Devices:** physical-device cases P1 to P14 and R1 to R6 not run. Emulator results are not device evidence; hardware-backed Keystore is unverified.
- **R-B7 Play declarations:** foreground-service (microphone) declaration, data safety form, target-SDK requirements **[Unverified]**.
- **R-B8 Backend verification:** resolved. The backend changes passed Ruff, strict mypy and the PostgreSQL suite under Python 3.11 in CI run 46593937090 (220 tests, 0 failures, 0 skipped; 22 of them new).

## Other open items
- Rate-limit defaults must be set by measurement (reconnect replay bursts, Full-Day VAD gating).
- R8 minification is off (no shrinking or obfuscation); enabling it needs keep rules and a device retest.
- Backend dependency licences (L4) and a dependency vulnerability scan (L5) not done.
- Backup retention period still undecided (privacy steering).
- Jest intermittent failure: **root cause found and fixed.** In one of 12 local runs, 7 tests failed. Injecting a 200 ms delay into opening the test store reproduced exactly 7 failures, all in `historyScreens.test.tsx` (7 of its 8 tests). The harness's `settle()` waited a fixed 5 timer ticks, while opening the store does real asynchronous I/O (sql.js loads and compiles WebAssembly), so a slow load left the screen in its "opening" state during the assertions. This was a test-timing race, not an app defect (the app shows the opening state by design; devices use op-sqlite). `settle()` now waits for the store to leave `opening` (bounded at 5 s); with 200 ms and 1 s injected delays all 139 tests pass. The "worker process has failed to exit gracefully" warning remains (it appears without the new tests too) and is unrelated.

## Verification
| Check | Result |
|---|---|
| App: `tsc`, ESLint (0 errors), Jest | Passed; 139 tests (120 before, 19 new) |
| Android: `compileDebugKotlin`; signed staging `assembleRelease` (arm64-v8a, dependency verification enforced) | Passed locally |
| Release guards (no environment, cleartext URL, loopback URL, no key, debug keystore, renamed debug key) | Each refused locally |
| `check_release_apk.py` on the staging APK; debug APK as negative control | All checks passed; the negative control failed as expected |
| Backend: Ruff format and lint (0.17.6, the locked version) | Passed |
| Backend: mypy `--strict` on `limits.py`, `log_redaction.py` and `config.py`; `tests/test_stream_limits.py` (11 tests) | Passed locally with a tooling-only Python 3.13 environment (CI uses 3.11 and the lock) |
| Backend: Ruff, strict mypy, PostgreSQL suite under Python 3.11 with the locked dependencies (including `test_stream_limits.py`, `test_stream_limits_api.py`, `test_idempotency.py` and the migration tests with 0004) | Passed in CI run 46593937090: 220 tests, 0 failures, 0 skipped |
| Workflow YAML parse; `bash -n` on the emulator script | Passed |
| GitHub Actions run 46593937090 (commit `5395435`) | All four jobs passed: backend; app-js (tsc, ESLint, Jest); android-transport (68 JVM tests, 4 end-to-end tests skipped there and run separately against the real backend: 4 of 4 passed); android-store-runtime (release guards, signed staging release with dependency verification, APK inspection, emulator store, privacy and release smoke tests). No Node 20 deprecation warnings |
