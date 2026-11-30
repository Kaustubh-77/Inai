# Third-party notices (local encrypted store)

These notices cover the components added by the encrypted local store. They must ship with every
release build (for example on an in-app "Open-source licences" screen and in the store listing
materials). Full licence texts are in `legal/licenses/`. This file does not yet cover the other
npm, Gradle and Python dependencies. A full inventory is a release-checklist item.

## SQLCipher Community Edition 4.19.0 (BSD-3-Clause style)

- Source: bundled in `@op-engineering/op-sqlite` 19.0.6 at `cpp/sqlcipher`.
- Copyright (c) 2025, ZETETIC LLC. All rights reserved.
- Licence: `legal/licenses/SQLCipher-BSD.txt`. The licence requires the copyright notice, the
  conditions and the disclaimer to be reproduced in the documentation or other materials supplied
  with binary distributions.
- Based on SQLite 3.53.4, which is in the public domain.

## OpenSSL 3.6.2 (Apache License 2.0)

- Used by SQLCipher for cryptography. On Android it is the prebuilt `libcrypto.so` and `libssl.so`
  from `io.github.ronickg:openssl:3.6.2-3` (a third-party ndkports repackaging, not published by the
  OpenSSL project).
- Licence: Apache License 2.0, `legal/licenses/Apache-2.0-openssl.txt`. This is the licence file
  inside the AAR. The AAR's POM still names the older "OpenSSL and SSLeay" licence, which applied
  to OpenSSL 1.x. OpenSSL 3.x is Apache-2.0.
- Supply chain: pinned exactly, enforced by Gradle dependency verification
  (`app/android/gradle/verification-metadata.xml`). See `docs/architecture/platform-provider-validation.md` D1.

## op-sqlite 19.0.6 (MIT)

- Copyright 2021 Oscar Franco. Licence: `legal/licenses/op-sqlite-MIT.txt`.

## Status by platform

- Android: the encrypted store is implemented. Runtime encryption is verified on an emulator in CI
  (see `docs/progress.md`).
- iOS: encrypted offline storage is **incomplete and deferred** (Android-first decision, 2026-12).
  The iOS CocoaPods dependency `OpenSSL-Universal` is not yet reviewed and its notice is not
  included. No unencrypted fallback exists. The Swift key-module source under `app/ios/Inai/LocalStore` has
  never been compiled or run, and the Keychain wiring is not done. The JS driver fails closed
  (`LocalStoreUnavailableError`) when the key module is missing. The iOS store stays unavailable
  until it is built and tested on macOS and a physical iPhone. iOS is not claimed as supported.
