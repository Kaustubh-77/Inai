# Inai mobile app

React Native 0.88 + TypeScript (New Architecture) for Android and iOS. Requirements, design and tasks: `.kiro/specs/inai-mvp/`.

## Layout
- `App.tsx`: service wiring (auth, REST client, native engine) and navigator.
- `src/domain/`: types, recording projection (state machine), search normalisation.
- `src/native/`: typed native-engine contract (`engineTypes.ts`), TurboModule codegen spec (`specs/`), bridge payload validation, unavailable and fake engines.
- `src/api/`: REST client (token in the `Authorization` header only, problem-details errors).
- `src/auth/`: `AuthService` integration point. Firebase is not wired yet because no Firebase project exists.
- `src/screens/`, `src/ui/`, `src/i18n/`, `src/state/`: accessible UI.

## Rules enforced here
- No audio in JavaScript. The native engine owns capture, VAD, chunking, the replay buffer and transport. JS projects engine state and can re-attach after a restart (`getEngineStatus`).
- Partial captions stay in memory, are styled and labelled "Live", and are hidden from screen readers. Finals are announced politely when the setting is on.
- Only verified languages from `GET /v1/languages` are offered. No default language and no assumed audio format.
- Interruptions, gaps and errors show a persistent banner and trigger haptics. A user pause does neither.

## Commands
```bash
npm install
npm run check        # tsc + eslint + jest
npm start            # Metro
npm run android      # needs JDK 17+ and the Android SDK
npm run ios          # needs macOS, Xcode and CocoaPods
```

The search normalisation must pass `../shared/test-vectors/search-normalization.v1.json`, which the backend tests use too.
