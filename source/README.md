# VELA — XDCC Downloader (source)

A lightweight IRC client specialised in XDCC/DCC downloads, for Android 10+ (Kotlin, Jetpack
Compose) and Windows 10/11 x64 (Python, Qt). It downloads files you are entitled to, from the
servers and channels you configure. No servers, channels or bots are preloaded; the optional
Global index mode queries third-party search services live (PW Search Engine; xdcc.eu if you turn
it on), only after your consent.

**No ads. No trackers, telemetry, analytics or third-party crash reporting.**

## What it does

- One flow: Search → Results → Download, with collapsible filters and live result counts.
- Local full-text index fed by your sources: every channel VELA joins becomes a source
  automatically (bot announcements), plus packlist URLs and imported files.
- Optional global index mode (explicit consent): live search on PW Search Engine (only the
  longest word of the query is sent; results are stored and filtered locally), plus index
  endpoints and snapshots in the open "VELA Global Index v1" format (`docs/en/M6_DESIGN.md`).
  Scopes: one channel, one network or every network.
- Optional xdcc.eu live search (off by default, separate consent): international networks such as
  Rizon or Abjects; the whole query is sent, at most one request every 2 seconds, no automatic retry.
- Search status always visible: spinner within 100 ms, per-service state ("waiting", "searching…",
  "8 received", "not available"), elapsed time and limit after 10 s, Stop and Retry, results usable
  as soon as the first service answers, screen-reader announcements at start and end.
- Download queue with DCC RESUME, pause, verification and a single state machine
  (`docs/en/CONTRACTS.md` §1).
- An IRC command panel that shows and explains every command sent or received; passwords are
  always masked.
- Security defaults: DCC offers to private, loopback, link-local, multicast and reserved
  addresses are blocked (also after DNS resolution); unrequested offers are never accepted
  automatically; random nick and `MODE +i`; downloaded files are never executed.
- Interface in English, Italian and German (system language by default, English fallback).

## Layout

| Path | Content |
|---|---|
| `android/` | Android app: modules `app`, `core-irc`, `core-dcc`, `data` |
| `windows/` | Windows app: `src/vela` (`core_irc`, `core_dcc`, `data`, `download`, `services`, `ui`), `tests`, `packaging` |
| `fixtures/` | JSON test cases shared by both platforms (parsers, explainer, state machine, global index) |
| `tools/` | Code generators, checks, local fake IRC server, release builder |
| `golive_src/` | Source of the HTML guide |
| `promo/` | Remotion project of the promotional spot |
| `docs/en/` | Contracts, global index design, decision log, changelog |

## Build

See `BUILD.md`.

## Known limits

- Verified against local test servers (IRC/XDCC and HTTP index) and the Android emulator;
  not on every real network or device.
- The Windows build is not code-signed and has no installer; the APK is self-signed.
- PW Search Engine is a third-party service: VELA uses the plain-text interface of its own mIRC
  add-on, which is not documented for other apps and can change or stop at any time. The networks
  it lists accept only unencrypted IRC on port 6667 (checked 2026-12-16).
- The PW live search and one real transfer were verified on Windows against a real network
  (2026-12-16); Android was verified with unit tests and the emulator only.
- xdcc.eu publishes no API and no terms for apps, and gave no explicit permission (checked
  2026-12-17, `docs/en/DECISIONS.md` D-052): VELA reads its public search page, never runs its
  scripts, analytics or ads, and keeps the provider off until you consent. A change of the page
  stops the provider with an "unreadable answer" message.
- The xdcc.eu search was verified on Windows against the real service (2026-12-17); Android with
  unit tests only.
- Archive extraction (ZIP/RAR/TAR) is not available yet.

Only download content you are entitled to and follow the rules of each IRC network.

Copyright 2026 michele-tn — Apache License 2.0.
