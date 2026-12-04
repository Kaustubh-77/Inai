# Local demo build overrides (v1.0.0-demo)

This document describes the two local development overrides that were applied when the published APK `inai-1.0-demo-arm64-debug.apk` was built. **It is a description of the local demo build, not a committed application configuration.** The committed `app/src/config.ts` is unchanged and keeps the defaults shown on the `-` lines below.

Release: <https://github.com/Kaustubh-77/Inai/releases/tag/v1.0.0-demo>

## The two differences from the committed defaults

| Setting | Committed default (tag `v1.0.0-demo`) | Published demo APK |
|---|---|---|
| `DEV_TARGET` | `'emulator'` | `'device'` |
| `devTestBackendAuth` (in `devConfig()`) | `false` | `true` |

```diff
--- a/app/src/config.ts
+++ b/app/src/config.ts
@@ -93 +93 @@ export function releaseConfig(info: BuildInfo | null | undefined): AppConfig {
-const DEV_TARGET: 'emulator' | 'device' = 'emulator';
+const DEV_TARGET: 'emulator' | 'device' = 'device';
@@ -104 +104 @@ function devConfig(): AppConfig {
-    devTestBackendAuth: false,
+    devTestBackendAuth: true,
```

The line numbers refer to `app/src/config.ts` at tag `v1.0.0-demo`.

## What each override does

- `DEV_TARGET = 'device'`: the development configuration calls `localhost:8000` on the phone, which `adb reverse` forwards to the backend on the judge's computer. With the committed value `'emulator'`, the app calls `10.0.2.2:8000`, which is correct only for the Android emulator.
- `devTestBackendAuth: true`: turns on the development-only test sign-in, which works only with the loopback test server. With the committed value `false`, the app does not sign in to that server.

Neither value is a secret. The committed defaults are not changed by this document.

## What this means

- Building directly from tag `v1.0.0-demo` without these two overrides does **not** reproduce the published demo's configuration, and the resulting app will not sign in to the test server.
- Exact source-to-binary reproducibility is **not** claimed. A self-built APK is signed with the builder's own debug key, so its checksum differs from the published SHA-256.
- Do not commit these overrides to a release configuration. Release builds ignore `devTestBackendAuth` and take their endpoints from the native build configuration.

Judge instructions: [`judge-local-setup.md`](judge-local-setup.md).
