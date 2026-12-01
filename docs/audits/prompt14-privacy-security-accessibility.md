# Prompt 14: privacy, security and accessibility audit (T8.2, T8.1), Android-first

Date: 2026-12. Scope: backend (`backend/src`), app (`app/src`, `app/App.tsx`), Android native (`app/android/app/src/main`). iOS is deferred (Android-first) and was not audited.

Method: three independent static reviews (backend security, app and Android security, accessibility), each finding checked against the code before fixing, then automated tests. Status words:
- **Fixed**: changed and covered by a test that was run, unless the row says otherwise.
- **Fixed (CI)**: changed, with tests that run only in GitHub Actions (backend database tests, mypy, the emulator job). They passed in run 46579061307 (commit `282fb8f`).
- **Accepted** or **Open**: documented residual risk.

## Verification run locally (2026-12)
| Check | Result |
|---|---|
| App: `tsc`, ESLint (0 errors), Jest | 120 of 120 tests passed (100 before this prompt, 20 new) |
| Android: `testDebugUnitTest`, `lintDebug`, `assembleDebug` (arm64-v8a) | Passed; 68 JVM tests, 4 skipped (the backend end-to-end tests need PostgreSQL and run in CI) |
| CI debug APK with the self-test entry (`-PinaiBundleDebug`) | Builds; the self-test code is in that bundle and absent from a normal `index.js` bundle |
| `-PinaiBundleDebug` with a release task | Build refused (guard verified) |
| Merged release manifest | `usesCleartextTraffic="false"`, `allowBackup="false"`; exported: `MainActivity` (launcher) and AndroidX `ProfileInstallReceiver` (requires the system `DUMP` permission) |
| Backend: Ruff format and lint | Passed |
| Backend: mypy, pytest (database and unit) | Not run locally (Windows Application Control blocks the venv Python). Passed in CI run 46579061307: 198 tests |
| Emulator job (store, privacy screen, backup) | Passed in CI run 46579061307 after two harness fixes (runs 46573430063 and 46577390853 failed; see S4 and `docs/progress.md`) |

## T8.2 privacy and security

| # | Finding | Severity | Status | Change and evidence |
|---|---|---|---|---|
| S1 | Recording was not blocked on consent. Nothing recorded acknowledgements (`consent_records` unused, no `POST /v1/consents`). The app kept consent in memory only, so after a sign-out the next account in the same process skipped the notices | High | Fixed (CI) for the backend; Fixed for the app | `consents.py`; `POST /v1/consents`; `GET /v1/me` returns consent state; `stream.start` closes with `consent_required` (4017) unless the current versions of both notices are acknowledged. The app gates per account on the server state, caches it per uid for offline restarts, and clears it on sign-out. Tests: `backend/tests/api/test_consents.py` (CI), `app/__tests__/privacyA11y.test.tsx` |
| S2 | The native client did not know close code 4017, so it would have reconnected and retried forever | High (introduced by S1, caught before shipping) | Fixed | `CloseReason.CONSENT_REQUIRED` and `TerminalReason.CONSENT_REQUIRED` (terminal, never retried); JS shows the notice and asks the server again. Test: `StreamClientTest` "a start refused for missing consent…" |
| S3 | No account-deletion UI | High | Fixed | Settings: Delete account with a confirmation. Order: `DELETE /v1/me`, then wipe the local store and key, then sign out. A 503 `account_deletion_incomplete` keeps the user signed in and explains how to retry. Tests in `privacyA11y.test.tsx` |
| S4 | "Hide in app switcher" did nothing | High | Fixed (Android); emulator check (CI) | New native module `InaiDeviceSettings` sets `FLAG_SECURE`; `MainActivity.onCreate` applies the stored value before the first frame. The toggle is hidden where the module is absent (iOS). The emulator script checks the window flag after enabling it, after a cold start, and after disabling it. The first CI run (46573430063) failed the cold-start check because the self-test set only the native flag; on the normal start `AppContext` re-applied the stored `hideInAppSwitcher` preference (unset, so off). The self-test now stores the preference as the Settings screen does, and the script also checks that the preference is still enabled after the cold start |
| S5 | Sign-out or account switch during capture left the foreground service streaming with the old account's token | Medium | Fixed | Sign-out and deletion are refused while the engine is starting, capturing, paused, interrupted or stopping. Test in `privacyA11y.test.tsx` |
| S6 | A failed local wipe was swallowed, and a sync in flight could write during a wipe | Medium | Fixed | The wipe failure is shown. `SyncEngine.stop()` ends syncing for good and checks before every local write; the wipe awaits it (bounded to 2 s). Test in `store.test.ts` |
| S7 | SQL error messages, which include statement parameters and so transcript text, could reach logs (`log.exception` in final persistence, SQLAlchemy defaults) | Medium | Fixed (CI) | `hide_parameters=True` on the engine; final-processing errors log the exception type only. Test: `test_security_config.py` (CI) |
| S8 | `FIREBASE_AUTH_EMULATOR_HOST` or `INAI_ASR_PROVIDER=fake` would be accepted in production | Medium | Fixed (CI) | `INAI_ENV` (default `production`). Both are refused outside `dev`. Test: `test_security_config.py` (CI) |
| S9 | No size bound on WebSocket text frames, and no limit on unauthenticated sockets or per-user event rates | Medium | Partly fixed | Text messages over 16 KiB are rejected before parsing (test in CI). **Open:** Uvicorn `--ws-max-size` (documented in `backend/README.md`), plus connection and event rate limits at the proxy or app, before staging (T9.1). *Prompt 15: app-level limits added; proxy limits still open (see `prompt15-android-release.md`)* |
| S10 | A malformed conversation cursor caused a 500 and a database error | Low | Fixed (CI) | Cursor values are type-checked and return 400. Test: `test_security_config.py` (CI) |
| S11 | Capture could start from an activity that was alive but in the background | Low | Fixed (compiled; device test open) | `startCapture` requires the activity lifecycle to be at least RESUMED |
| S12 | The CI-only self-test entry could be bundled into a release | Low | Fixed | The Gradle guard refuses `-PinaiBundleDebug` with release tasks (verified locally) |
| S13 | Cleartext traffic in release | Needed confirmation | Verified compliant | Merged release manifest has `usesCleartextTraffic="false"`; `configureEngine` accepts only `wss://` in non-debuggable builds and no query strings. The CI job now checks the release manifest |
| S14 | REST routes do not check token revocation (WebSocket and deletion do) | Low | Accepted | A revoked user keeps REST access for at most the token lifetime (1 hour). Revisit before launch |
| S15 | Conflict responses on client-chosen ids (409 `id_conflict`, `INVALID_CONVERSATION`) confirm that a UUID exists for some user | Low | Accepted | Requires knowing a random UUID. Revisit with composite keys if needed |
| S16 | Reusing an `Idempotency-Key` across different operations silently skips the second one | Low | Fixed in Prompt 15 (CI-verified, run 46593937090) | Migration 0004 binds each key to the operation and target IDs; reuse returns 422 `idempotency_key_reused`. The request body is not part of the binding |
| S17 | Search terms in URLs (`/v1/search?q=`) could appear in access logs | Low | Open (deployment) | Documented: disable or redact query strings in access logs. *Prompt 15: redacted in Uvicorn's logs; proxy logs still open* |
| S18 | Release builds are signed with the debug key | Low | Open (T9.2) | A release signing config is needed before any distribution. *Prompt 15: debug key refused for release; real upload key not set up* |
| S19 | Notice text lives in the app while versions live in the server config, so they can drift | Low | Accepted with process | `backend/README.md`: change versions only together with the shipped text. Serving notice text from the server is a follow-up |

Compliant without change (checked in code): no audio persisted anywhere (DB, files, SharedPreferences, logs; replay buffer memory-only and bounded); tokens only in the first WebSocket message and in the Authorization header, never in URLs or logs; every REST and WebSocket query scoped by the verified user, with not-found identical for foreign ids (existing tests); account deletion cascades every table (existing tests; consent records now covered too); tombstones carry ids only; export is owner-only with `no-store`; Sarvam adapter refuses without the data-terms flag and key, which are never logged; the foreground service is `exported=false` with an immutable Stop intent; the notification shows no transcript text; partial captions are never stored or announced; the SQLCipher store fails closed with no unencrypted fallback; backups are excluded.

## T8.1 accessibility

Contrast, computed with the WCAG formula (`theme.ts`). Standard theme: text pairs 6.47 to 17.74 (target 4.5), borders 4.39 to 4.83 (target 3). High contrast: every text pair 16.96 to 21 (target 7). Tests now also cover border/background at 3:1 and the disabled-button colours.

| # | Finding | Severity | Status | Change |
|---|---|---|---|---|
| A1 | Caption size, contrast, announcements and privacy screen reset on every restart | High | Fixed | Stored in device settings (Android SharedPreferences, backup-excluded); the app waits for them before the first screen. Corrupt values are ignored. Consent and the dev preview flag are never stored. Tests |
| A2 | Privacy toggle did nothing | High | Fixed | See S4 |
| A3 | Recording screen did not scroll; at 200% font with banners, Pause/Stop could leave the screen | Medium | Fixed in code (device check open) | Status and banners scroll inside a bounded area (at most 45% of the height); the controls and caption list stay visible |
| A4 | An open capture gap had no persistent banner (only an inline marker) | Medium | Fixed | Banner while any gap is open. Test |
| A5 | No haptic until the capability call returned, and none for errors | Medium | Fixed | Haptics on by default; errors vibrate. Test |
| A6 | Banners not announced on iOS | Medium | Fixed in shared code (iOS untested) | `announceForAccessibility` on iOS; Android uses the live region. The banner now has one label, without the warning glyph |
| A7 | Conversation detail rendered every message (no virtualisation) | Medium | Fixed | Local and online detail use `FlatList` with the title controls in the header. Existing tests pass. Long-transcript performance on a device is open |
| A8 | Disabled buttons at 50% opacity: contrast 2.4 to 3.2 | Medium | Fixed | Muted text on the surface colour with a dashed border (6.87:1 standard, 16.96:1 high contrast). Test |
| A9 | Headings at 1.29 times line height, dates at 1.36 (Indic marks can clip) | Medium | Fixed | 1.5 times. Rendering of Tamil, Telugu, Kannada and Malayalam on a device is open |
| A10 | Edit, Revert and Bookmark had the same screen-reader label on every message | Medium | Fixed | The label includes the first words of the message |
| A11 | Selected language shown only by a "✓" in the label | Low | Fixed | `accessibilityState.selected`; the tick is visual only. Test |
| A12 | Status bar stayed dark in high contrast | Low | Fixed | Follows the theme |
| A13 | "A-" and "A+" read aloud literally | Low | Fixed | "Smaller captions" and "Larger captions" |
| A14 | Loading and the caption-size value were not live regions | Low | Fixed | Polite live regions |
| A15 | Stale reference to `theme.test.ts` | Low | Fixed | Contrast tests in `domain.test.ts` and `privacyA11y.test.tsx` |
| A16 | "★ Bookmarked" glyph may be read aloud | Low | Open | Cosmetic; review with TalkBack |
| A17 | Caption scale (2x) multiplies system font scale (up to 4x) | Low | Open | Decide with users whether to cap the combined size |

Not verifiable statically: TalkBack behaviour, focus order on a device, real font scaling at 200%, Indic glyph shaping, and usability with deaf and hard-of-hearing participants (required by the steering; not done).
