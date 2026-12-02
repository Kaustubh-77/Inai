# Third-party licences: Android release (Prompt 15)

Date: 2026-12-01. Scope: what ships in the Android release APK. iOS is deferred. The backend runs on servers and is not distributed to users; its dependency review is open (L4).

## How the inventory was produced
- **JS:** the npm packages whose modules are in the release bundle, taken from the bundle's source map (`npx react-native bundle --platform android --dev false --minify true --entry-file index.js --sourcemap-output <map>`), with the licence in each `package.json`. Build tools (Babel, Metro, the CLI) are not in the bundle and are not listed.
- **Android:** the resolved `releaseRuntimeClasspath` (`./gradlew :app:dependencies --configuration releaseRuntimeClasspath` with the staging properties), with the licence declared in each POM, following parent POMs.
- Reproduce with `node app/scripts/license-inventory.js --sourcemap <map> --gradle-deps <file> --markdown <out.md>`. It exits 1 if a licence is unknown or outside the allow-list (MIT, ISC, Apache-2.0, BSD-2-Clause, BSD-3-Clause, 0BSD, MIT OR Apache-2.0).

## Result
148 components: 39 npm packages and 109 Maven artefacts (the Maven list includes a few requested-but-superseded versions, so it slightly over-counts). 61 MIT, 86 Apache-2.0, 1 BSD-3-Clause (`com.parse.bolts:bolts-tasks`). No copyleft licence (GPL, LGPL, AGPL, MPL), no unknown licence, and no non-commercial licence in the shipped code.

One declared licence was corrected by hand: `io.github.ronickg:openssl` 3.6.2 (the OpenSSL build that SQLCipher links) declares the pre-3.0 "OpenSSL and SSLeay" licence in its POM. OpenSSL 3.0 and later are Apache-2.0. The override and its reason are in `REVIEWED` in the script.

The npm tree also contains `caniuse-lite` (CC-BY-4.0). It is a build-time dependency (browser data for Babel) and is not in the release bundle.

## Native code not visible in POMs (reviewed by hand)
| Component | Source | Licence | Notes |
|---|---|---|---|
| SQLCipher (community edition) | Compiled from `@op-engineering/op-sqlite/cpp/sqlcipher` (`USE_SQLCIPHER`) | BSD-3-Clause (Zetetic LLC) | Binary redistribution must reproduce the copyright notice and licence text |
| SQLite 3.53.4 | Amalgamation inside SQLCipher | Public domain | No obligation |
| libSQL sources | Present in op-sqlite (`cpp/libsql`) | MIT | op-sqlite's CMake compiles `cpp/sqlcipher` only when `sqlcipher: true`; not confirmed at the binary level |
| OpenSSL 3.6.2 | `io.github.ronickg:openssl` prebuilt | Apache-2.0 | See above |
| React Native native dependencies | Versions from React Native 0.88.1 `gradle/libs.versions.toml`, linked into `react-android`: Boost 1.83 (BSL-1.0), double-conversion 1.1.6 (BSD-3-Clause), fast_float 8.0.0 (Apache-2.0, MIT or BSL-1.0), fmt 12.1.0 (MIT), Folly 2024.11.18 (Apache-2.0), glog 0.3.5 (BSD-3-Clause), gflags 2.2.0 (BSD-3-Clause), nlohmann/json 3.11.2 (MIT) | As listed | Which of these are in the shipped `.so` files was not checked binary by binary |

## Backend optional extra: local test speech recognition (reviewed 2026-12-02)
This applies only to the backend's optional `sherpa` extra (`uv sync --extra sherpa`). The development test server uses it. It is **not in the Android APK** and not in the default backend or CI install, and the backend isn't distributed to users. Each licence was checked at its source:

| Component | Version | Licence | Verified from | Notes |
|---|---|---|---|---|
| sherpa-onnx (k2-fsa) | 2.0.3 | Apache-2.0 | Upstream `LICENSE` (github.com/k2-fsa/sherpa-onnx) and the `LICENSE` file inside the installed wheel | Python package, in `backend/uv.lock` |
| sherpa-onnx-core (k2-fsa) | 2.0.3 | Apache-2.0 | Installed package metadata (`License: Apache-2.0`) | Native libraries `libsherpa-onnx-c-api.so` and `libsherpa-onnx-cxx-api.so` |
| ONNX Runtime (Microsoft) | Bundled in the sherpa-onnx wheel as `libonnxruntime.so`; version not determined | MIT | PyPI metadata for `onnxruntime` (Microsoft Corporation, "OSI Approved :: MIT License") | The exact bundled version, and its third-party notices file, are not checked |
| alsa-lib (`libasound`) | Bundled in `sherpa_onnx.libs`; version not determined | LGPL-2.1 | Upstream `COPYING` (github.com/alsa-project/alsa-lib) | Weak copyleft. It creates obligations only if the library is distributed. Not distributed today |
| Model `sherpa-onnx-streaming-zipformer-en-2023-06-26` | Hugging Face revision `672fbf1b30579d6585301139bb363f42a0ad4a24` | Apache-2.0 | The model's Hugging Face record (`cardData.license: apache-2.0`), at the exact pinned revision | Model files aren't in the repository. They're downloaded separately and checksum-verified before loading. The training data's (LibriSpeech) licence was not reviewed here |

Obligations:
- **Today:** none for distribution, because none of these is distributed.
- **If the backend, a container image or an on-device build ever includes them:**
  - ship the Apache-2.0 licence and any `NOTICE` files;
  - ship the MIT notice for ONNX Runtime;
  - meet LGPL-2.1 for `libasound`: the licence text, the source offer, and permission to relink.

The Nemotron model was evaluated offline only, is not used by the project and is not listed.

## Obligations and open items
- **L1 (release blocker): notices are neither shown nor shipped.** MIT, BSD and BSL require the copyright notice and licence text with binary distribution; Apache-2.0 requires the contents of any `NOTICE` file. The app has no "Open-source licences" screen and the APK has no notices file. Generate the notices text from this inventory, ship it in the app and make it reachable from Settings before any distribution, internal testing tracks included.
- **L2:** collect the `NOTICE` files of the Apache-2.0 artefacts; this must be checked per artefact.
- **L3:** confirm the React Native native dependencies and libSQL against the shipped `.so` files.
- **L4:** the backend Python dependencies (`backend/uv.lock`) were not reviewed, except the optional `sherpa` extra (section above, 2026-12-02). The server is not distributed, but an AGPL dependency would still create obligations for network use. Not run locally (Windows Application Control blocks the backend virtual environment); it can run in CI.
- **L5 (security, not licensing):** no dependency vulnerability scan was run. Some shipped artefacts are old releases (for example OkHttp 4.9.2, pulled in by React Native). Run a scan (for example OSV) on `app/package-lock.json`, the release runtime classpath and `backend/uv.lock` before distribution.
- Rerun the inventory on every dependency change and before every release.

## Inventory (generated 2026-12-01)
| Kind | Component | Version | Licence |
|---|---|---|---|
| npm | @babel/runtime | 7.29.16 | MIT |
| npm | @op-engineering/op-sqlite | 19.0.6 | MIT |
| npm | @react-native/asset-utils | 0.88.1 | MIT |
| npm | @react-native/js-polyfills | 0.88.1 | MIT |
| npm | @react-native/normalize-colors | 0.88.1 | MIT |
| npm | @react-native/virtualized-lists | 0.88.1 | MIT |
| npm | @react-navigation/core | 7.25.0 | MIT |
| npm | @react-navigation/elements | 2.9.46 | MIT |
| npm | @react-navigation/native | 7.5.2 | MIT |
| npm | @react-navigation/native-stack | 7.21.1 | MIT |
| npm | @react-navigation/routers | 7.6.6 | MIT |
| npm | base64-js | 1.5.1 | MIT |
| npm | color | 4.2.3 | MIT |
| npm | color-convert | 2.0.1 | MIT |
| npm | color-name | 1.1.4 | MIT |
| npm | color-string | 1.9.1 | MIT |
| npm | escape-string-regexp | 4.0.0 | MIT |
| npm | fast-deep-equal | 3.1.3 | MIT |
| npm | invariant | 2.2.4 | MIT |
| npm | is-arrayish | 0.2.1 | MIT |
| npm | memoize-one | 5.2.1 | MIT |
| npm | metro-runtime | 0.87.3 | MIT |
| npm | nanoid | 3.3.20 | MIT |
| npm | nullthrows | 1.1.1 | MIT |
| npm | promise | 8.3.0 | MIT |
| npm | react | 19.3.0 | MIT |
| npm | react-freeze | 1.0.4 | MIT |
| npm | react-is | 18.3.1 | MIT |
| npm | react-native | 0.88.1 | MIT |
| npm | react-native-safe-area-context | 5.11.1 | MIT |
| npm | react-native-screens | 4.30.1 | MIT |
| npm | regenerator-runtime | 0.13.11 | MIT |
| npm | scheduler | 0.28.0 | MIT |
| npm | simple-swizzle | 0.2.4 | MIT |
| npm | stacktrace-parser | 0.1.11 | MIT |
| npm | use-latest-callback | 0.2.6 | MIT |
| npm | use-sync-external-store | 1.7.0 | MIT |
| npm | warn-once | 0.1.1 | MIT |
| npm | whatwg-fetch | 3.6.20 | MIT |
| maven | androidx.activity:activity-ktx | 1.8.1 | Apache-2.0 |
| maven | androidx.activity:activity | 1.8.1 | Apache-2.0 |
| maven | androidx.annotation:annotation-experimental | 1.4.1 | Apache-2.0 |
| maven | androidx.annotation:annotation-jvm | 1.9.1 | Apache-2.0 |
| maven | androidx.annotation:annotation | 1.9.1 | Apache-2.0 |
| maven | androidx.appcompat:appcompat-resources | 1.7.1 | Apache-2.0 |
| maven | androidx.appcompat:appcompat | 1.7.1 | Apache-2.0 |
| maven | androidx.arch.core:core-common | 2.2.0 | Apache-2.0 |
| maven | androidx.arch.core:core-runtime | 2.2.0 | Apache-2.0 |
| maven | androidx.autofill:autofill | 1.3.0 | Apache-2.0 |
| maven | androidx.cardview:cardview | 1.0.0 | Apache-2.0 |
| maven | androidx.collection:collection-jvm | 1.4.4 | Apache-2.0 |
| maven | androidx.collection:collection-ktx | 1.4.4 | Apache-2.0 |
| maven | androidx.collection:collection | 1.4.4 | Apache-2.0 |
| maven | androidx.concurrent:concurrent-futures | 1.1.0 | Apache-2.0 |
| maven | androidx.constraintlayout:constraintlayout-core | 1.0.0 | Apache-2.0 |
| maven | androidx.constraintlayout:constraintlayout | 2.1.0 | Apache-2.0 |
| maven | androidx.coordinatorlayout:coordinatorlayout | 1.2.0 | Apache-2.0 |
| maven | androidx.core:core-ktx | 1.17.0 | Apache-2.0 |
| maven | androidx.core:core-viewtree | 1.0.0 | Apache-2.0 |
| maven | androidx.core:core | 1.17.0 | Apache-2.0 |
| maven | androidx.cursoradapter:cursoradapter | 1.0.0 | Apache-2.0 |
| maven | androidx.customview:customview | 1.1.0 | Apache-2.0 |
| maven | androidx.drawerlayout:drawerlayout | 1.1.1 | Apache-2.0 |
| maven | androidx.dynamicanimation:dynamicanimation | 1.1.0 | Apache-2.0 |
| maven | androidx.emoji2:emoji2-views-helper | 1.3.0 | Apache-2.0 |
| maven | androidx.emoji2:emoji2 | 1.3.0 | Apache-2.0 |
| maven | androidx.fragment:fragment-ktx | 1.8.9 | Apache-2.0 |
| maven | androidx.fragment:fragment | 1.8.9 | Apache-2.0 |
| maven | androidx.graphics:graphics-shapes-android | 1.0.1 | Apache-2.0 |
| maven | androidx.graphics:graphics-shapes | 1.0.1 | Apache-2.0 |
| maven | androidx.interpolator:interpolator | 1.0.0 | Apache-2.0 |
| maven | androidx.lifecycle:lifecycle-common | 2.6.2 | Apache-2.0 |
| maven | androidx.lifecycle:lifecycle-livedata-core-ktx | 2.6.2 | Apache-2.0 |
| maven | androidx.lifecycle:lifecycle-livedata-core | 2.6.2 | Apache-2.0 |
| maven | androidx.lifecycle:lifecycle-livedata | 2.6.2 | Apache-2.0 |
| maven | androidx.lifecycle:lifecycle-process | 2.6.2 | Apache-2.0 |
| maven | androidx.lifecycle:lifecycle-runtime-ktx | 2.6.2 | Apache-2.0 |
| maven | androidx.lifecycle:lifecycle-runtime | 2.6.2 | Apache-2.0 |
| maven | androidx.lifecycle:lifecycle-viewmodel-ktx | 2.6.2 | Apache-2.0 |
| maven | androidx.lifecycle:lifecycle-viewmodel-savedstate | 2.6.2 | Apache-2.0 |
| maven | androidx.lifecycle:lifecycle-viewmodel | 2.6.2 | Apache-2.0 |
| maven | androidx.loader:loader | 1.0.0 | Apache-2.0 |
| maven | androidx.profileinstaller:profileinstaller | 1.3.1 | Apache-2.0 |
| maven | androidx.recyclerview:recyclerview | 1.2.1 | Apache-2.0 |
| maven | androidx.resourceinspection:resourceinspection-annotation | 1.0.1 | Apache-2.0 |
| maven | androidx.savedstate:savedstate-ktx | 1.2.1 | Apache-2.0 |
| maven | androidx.savedstate:savedstate | 1.2.1 | Apache-2.0 |
| maven | androidx.startup:startup-runtime | 1.1.1 | Apache-2.0 |
| maven | androidx.swiperefreshlayout:swiperefreshlayout | 1.1.0 | Apache-2.0 |
| maven | androidx.tracing:tracing | 1.2.0 | Apache-2.0 |
| maven | androidx.transition:transition-ktx | 1.7.0 | Apache-2.0 |
| maven | androidx.transition:transition | 1.7.0 | Apache-2.0 |
| maven | androidx.vectordrawable:vectordrawable-animated | 1.1.0 | Apache-2.0 |
| maven | androidx.vectordrawable:vectordrawable | 1.1.0 | Apache-2.0 |
| maven | androidx.versionedparcelable:versionedparcelable | 1.1.1 | Apache-2.0 |
| maven | androidx.viewpager2:viewpager2 | 1.0.0 | Apache-2.0 |
| maven | androidx.viewpager:viewpager | 1.0.0 | Apache-2.0 |
| maven | androidx.window:window-core-android | 1.5.1 | Apache-2.0 |
| maven | androidx.window:window-core | 1.5.1 | Apache-2.0 |
| maven | androidx.window:window | 1.5.1 | Apache-2.0 |
| maven | com.facebook.fbjni:fbjni | 0.7.0 | Apache-2.0 |
| maven | com.facebook.fresco:drawee | 3.7.0 | MIT |
| maven | com.facebook.fresco:fbcore | 3.7.0 | MIT |
| maven | com.facebook.fresco:fresco | 3.7.0 | MIT |
| maven | com.facebook.fresco:imagepipeline-base | 3.7.0 | MIT |
| maven | com.facebook.fresco:imagepipeline-native | 3.7.0 | MIT |
| maven | com.facebook.fresco:imagepipeline-okhttp3 | 3.7.0 | MIT |
| maven | com.facebook.fresco:imagepipeline | 3.7.0 | MIT |
| maven | com.facebook.fresco:memory-type-ashmem | 3.7.0 | MIT |
| maven | com.facebook.fresco:memory-type-java | 3.7.0 | MIT |
| maven | com.facebook.fresco:memory-type-native | 3.7.0 | MIT |
| maven | com.facebook.fresco:middleware | 3.7.0 | MIT |
| maven | com.facebook.fresco:nativeimagefilters | 3.7.0 | MIT |
| maven | com.facebook.fresco:nativeimagetranscoder | 3.7.0 | MIT |
| maven | com.facebook.fresco:soloader | 3.7.0 | MIT |
| maven | com.facebook.fresco:ui-common | 3.7.0 | MIT |
| maven | com.facebook.fresco:ui-core | 3.7.0 | MIT |
| maven | com.facebook.fresco:urimod | 3.7.0 | MIT |
| maven | com.facebook.fresco:vito-source | 3.7.0 | MIT |
| maven | com.facebook.hermes:hermes-android | 260318099.0.5 | MIT |
| maven | com.facebook.infer.annotation:infer-annotation | 0.18.0 | MIT |
| maven | com.facebook.react:react-android | 0.88.1 | MIT |
| maven | com.facebook.soloader:annotation | 0.12.1 | Apache-2.0 |
| maven | com.facebook.soloader:nativeloader | 0.12.1 | Apache-2.0 |
| maven | com.facebook.soloader:soloader | 0.12.1 | Apache-2.0 |
| maven | com.facebook.yoga:proguard-annotations | 1.19.0 | MIT |
| maven | com.google.android.material:material | 1.13.0 | Apache-2.0 |
| maven | com.google.code.findbugs:jsr305 | 3.0.2 | Apache-2.0 |
| maven | com.google.errorprone:error_prone_annotations | 2.15.0 | Apache-2.0 |
| maven | com.google.guava:listenablefuture | 1.0 | Apache-2.0 |
| maven | com.parse.bolts:bolts-tasks | 1.4.0 | BSD-3-Clause |
| maven | com.squareup.okhttp3:okhttp-urlconnection | 4.9.2 | Apache-2.0 |
| maven | com.squareup.okhttp3:okhttp | 4.9.2 | Apache-2.0 |
| maven | com.squareup.okio:okio | 2.9.0 | Apache-2.0 |
| maven | io.github.ronickg:openssl | 3.6.2-3 | Apache-2.0 (reviewed; declared: UNMAPPED (Dual OpenSSL and SSLeay License). OpenSSL 3.0 and later are licensed under Apache-2.0; the POM still names the pre-3.0 dual OpenSSL/SSLeay licence) |
| maven | javax.inject:javax.inject | 1 | Apache-2.0 |
| maven | org.jetbrains.kotlin:kotlin-annotations-jvm | 1.3.72 | Apache-2.0 |
| maven | org.jetbrains.kotlin:kotlin-bom | 1.8.22 | Apache-2.0 |
| maven | org.jetbrains.kotlin:kotlin-stdlib-common | 2.2.10 | Apache-2.0 |
| maven | org.jetbrains.kotlin:kotlin-stdlib-jdk7 | 1.8.22 | Apache-2.0 |
| maven | org.jetbrains.kotlin:kotlin-stdlib-jdk8 | 1.8.22 | Apache-2.0 |
| maven | org.jetbrains.kotlin:kotlin-stdlib | 2.2.10 | Apache-2.0 |
| maven | org.jetbrains.kotlinx:kotlinx-coroutines-android | 1.8.1 | Apache-2.0 |
| maven | org.jetbrains.kotlinx:kotlinx-coroutines-bom | 1.8.1 | Apache-2.0 |
| maven | org.jetbrains.kotlinx:kotlinx-coroutines-core-jvm | 1.8.1 | Apache-2.0 |
| maven | org.jetbrains.kotlinx:kotlinx-coroutines-core | 1.8.1 | Apache-2.0 |
| maven | org.jetbrains:annotations | 23.0.0 | Apache-2.0 |
| maven | org.jspecify:jspecify | 1.0.0 | Apache-2.0 |
