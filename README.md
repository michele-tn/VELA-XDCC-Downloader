# VELA — XDCC Downloader 0.2.2

Lightweight IRC client specialised in XDCC/DCC downloads, for Android 10+ and Windows 10/11 x64.
**No ads. No trackers.** Open `index.html` for the full interactive guide (works offline).

| Path | Content |
|---|---|
| `downloads/VELA-0.2.2-windows-x64.zip` | Windows 10/11 x64, portable (unzip, run `XDCCDownloader.exe`) |
| `downloads/VELA-0.2.2-android.apk` | Android 10+ (self-signed APK) |
| `source/` | Complete source code and build tools; start with `source/BUILD.md` |
| `media/` | 30-second spots (1920x1080 and 1080x1920) and screenshots used by the guide |

What changed: `source/docs/en/CHANGELOG.md`.

## Verify before running

Every file, source included, is listed in `SHA3-256SUMS.txt`.

```
sha3sum -a 256 -c SHA3-256SUMS.txt
openssl dgst -sha3-256 downloads/VELA-0.2.2-windows-x64.zip
python -c "import hashlib,sys;print(hashlib.sha3_256(open(sys.argv[1],'rb').read()).hexdigest())" downloads/VELA-0.2.2-android.apk
```

## Limits

- The Windows executable is not code-signed (SmartScreen will ask); the APK is self-signed.
- No built-in search index. The optional Global index mode queries third-party services live after your
  consent (PW Search Engine; xdcc.eu, off by default): their interfaces are not documented for apps and
  may change or stop at any time.
- Verified end-to-end against local test servers; behaviour on every real network may vary.

Only download content you are entitled to and follow the rules of each IRC network.

Copyright 2026 michele-tn — Apache License 2.0 (see `LICENSE` and `NOTICE`).
