# Building VELA from source

This folder contains everything needed to rebuild the published binaries: the Android app
(`android/`), the Windows app (`windows/`), the shared test fixtures (`fixtures/`), the design
tokens, the repository tools (`tools/`), the promotional spot (`promo/`) and the guide
(`golive_src/`). Versions below are the ones pinned in the build files; newer tools may work
but were not tested.

No step contacts an IRC server, bot or index: tests use local fakes only.

## Android (Android 10+ APK)

Requirements:

- JDK 17 or newer (the build was verified with JDK 23).
- Android SDK with platform `android-37.1` (Compose needs API 37.1 at compile time) and
  build-tools `36.0.0`.
- Gradle comes from the wrapper (`gradle-wrapper.properties` pins Gradle 9.9.4); the Android
  Gradle Plugin (9.5.3), Kotlin (2.5.0) and every library version are pinned in
  `android/gradle/libs.versions.toml`.

Point the build at the SDK with the `ANDROID_HOME` environment variable or with
`android/local.properties` containing `sdk.dir=<path to the SDK>` (this file is local and not
published).

From `android/`:

```
gradlew assembleDebug          # app/build/outputs/apk/debug/app-debug.apk
gradlew test                   # unit tests of all modules (JVM, Robolectric)
gradlew lint                   # Android lint, expected: no issues
gradlew assembleRelease        # app/build/outputs/apk/release/app-release.apk
```

On Windows use `gradlew.bat`. If Java fails with "Unable to establish loopback connection",
set `TEMP`/`TMP` to a short path without spaces before running Gradle (D-005).

### Release signing

- With `android/keystore.properties` (not published) the release APK is signed with your key.
  The file holds `storeFile`, `storePassword`, `keyAlias` and `keyPassword`.
- Without it, the release APK is signed with the local debug key that the SDK generates on
  first use. The published APK was built this way: each machine has a different debug key, so
  a rebuilt APK has a different certificate and cannot update an installed one (D-047).

Check the signature with `apksigner verify --print-certs <apk>` (SDK build-tools).

## Windows (Windows 10/11 x64, portable folder)

Requirements: Python 3.13 (64-bit). All dependencies are pinned in `windows/requirements.txt`
(runtime) and `windows/requirements-dev.txt` (tests, linters, PyInstaller).

From `windows/`:

```
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m mypy src
.venv\Scripts\python.exe -m PyInstaller --noconfirm packaging\XDCCDownloader.spec
```

The last command produces `windows/dist/XDCCDownloader/` (one-folder build: run
`XDCCDownloader.exe`). If `packaging/app.ico` is missing, create it first with
`.venv\Scripts\python.exe packaging\make_ico.py`.

Run from source: `set PYTHONPATH=src` then `.venv\Scripts\python.exe -m vela`.
`VELA_DATA_DIR` overrides the data folder (useful for tests).

There is no installer: the portable folder is the deliverable.

## Shared resources and tools (from the repository root)

| Command | Purpose |
|---|---|
| `python tools/gen_strings.py [--check]` | Android `strings.xml` (en/it/de) → `windows/src/vela/i18n/*.json` |
| `python tools/gen_tokens.py [--check]` | `design_tokens.json` → Android `Color.kt` and Windows `tokens.qss` |
| `python tools/contrast_check.py` | WCAG contrast of every design-token pair |
| `python tools/scan_trackers.py --deps <deps.txt> --manifest <AndroidManifest.xml>` | Fails on known ads/analytics/crash-reporting SDKs (input: `gradlew :app:dependencies --configuration releaseRuntimeClasspath`) |
| `python tools/fake_irc_server.py <folder>` | Local IRC/XDCC test server on loopback, serving the files of `<folder>`; `FAKE_DCC_IP=127.0.0.1` to test the Windows app on the same PC |
| `python tools/build_golive.py --win-dir … --apk …` | Rebuilds the whole `Golive/` folder (guide, binaries, source, SHA3-256 sums) |

The Android string resources are the single source of truth for UI text on both platforms:
edit `android/app/src/main/res/values*/strings.xml`, then run `gen_strings.py`.

## Promotional spot (optional)

Requirements: Node.js 24 and Python 3 with the packages in `promo/tools/requirements.txt`
(NumPy for the procedural soundtrack, segno for the QR codes of the end card). From `promo/`:

```
npm ci
python -m pip install -r tools/requirements.txt
python tools/make_qr.py  # writes public/qr/guide.png and public/qr/repo.png
npm run audio        # writes public/audio/spot.wav (promo/tools/make_audio.py)
npm run render:h     # out/vela-spot-1920x1080.mp4
npm run render:v     # out/vela-spot-1080x1920.mp4
```

Remotion is free for individuals and non-commercial open-source projects; check its license
before any commercial use.

## Documentation

- `docs/en/CONTRACTS.md`: binding contracts (download state machine, data invariants, error
  codes, security rules). Source comments cite them as `CONTRACTS §n`.
- `docs/en/M6_DESIGN.md`: search modes, the open "VELA Global Index v1" format and its sync
  protocol (`M6_DESIGN §n`).
- `docs/en/DECISIONS.md`: decision log (`D-0nn`).

## License

Apache License 2.0, copyright 2026 michele-tn (`LICENSE`, `NOTICE`). Third-party components
keep their own licenses.
