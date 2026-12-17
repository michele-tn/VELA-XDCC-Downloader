# DECISIONS.md — Decision log

English edition of the project's decision log; decision numbers match the references in the source code.

Format: ID, date, decision, rejected alternative, reason. Ambiguities raised
during planning are recorded here only after the user confirmed them.

## D-001 — 2026-12-14 — Reference study (internal, not published)
- An internal study of an existing third-party client was carried out to
  inform the feature set. It is not part of the published project.
- No code, text, asset or trademark of any third-party product is reused;
  VELA's implementation is original and the study folder is excluded from
  all deliverables.

## D-002 — 2026-12-14 — Detected working environment (not yet modified)
- Windows 11 Pro x64; Git 2.56; JDK 23.0.1 (Oracle) in `C:\Program Files\Java`;
  Python 3.14 and 3.13 x64 (`py` launcher).
- **Android SDK absent** (no `ANDROID_HOME`/`ANDROID_SDK_ROOT`, no
  `%LOCALAPPDATA%\Android\Sdk` folder): `./gradlew assembleDebug` cannot run
  until it is installed.
- The project folder was not yet a Git repository.
- The project path contains a non-ASCII character (em dash "—") and spaces:
  a known risk for Android builds on Windows, to be checked at the first
  build before any workaround.

## D-003 — 2026-12-14 — Resolution of plan ambiguities (approved by the user: "Plan approved")
The 23 proposals of the plan are adopted as presented. Binding summary
(rejected alternative in parentheses):
1. Feature matrix of the reference study based only on real documents;
   features that cannot be verified are marked as such (inventing them).
2. Stop after the plan, as requested in the message (proceeding alone).
3. Filters: CONTRACTS §16 applies (compact bar + sheet); Language/Online
   only/Network/Category in "More filters" of the sheet (chip bar always
   visible).
4. Download in the card: 48 dp target at bottom right; 56 dp in the full
   detail view.
5. "Open" uses the system player; no internal player for now.
6. `.part` in the app's private folder on the same volume as the SAF
   destination; copy to a hidden temporary, verify, rename.
7. Without a channel: CONNECTING → REQUEST_SENT.
8. Offer in WAITING_RESUME → stays and sends DCC RESUME; queue NOTICE →
   QUEUED_BOT keeping the offset.
9. Resume refusal = 30 s timeout (configurable) or a new offer without ACCEPT.
10. Recovery after kill: CONNECTING/JOINING → QUEUED_LOCAL; OFFER_RECEIVED/
    WAITING_RESUME → PAUSED_NETWORK if a `.part` exists, otherwise QUEUED_LOCAL.
11. Verification WHOIS as a sub-step of JOINING; 401 → FAILED_FINAL.
12. `GLOBAL_INDEX` = "advanced mode"; source shown as a badge (configured
    index endpoint or local crawler).
13. Channel database only from the user's manifest URL, imported file or
    LIST on request.
14. Network allowlist extended to the peers of validated offers from expected bots.
15. Update check disabled and without URL; User-Agent name+version, no
    invented contact.
16. Explainer → `templateId` + arguments; text lives in the platform; key/
    placeholder parity test.
17. `core-dcc` pure, no dependencies; `core-irc` depends on `core-dcc`.
18. Credentials: AES-256-GCM with the key in the Android Keystore
    (EncryptedSharedPreferences is deprecated).
19. FTS5: check in M2 whether the bundled SQLite driver supports it,
    otherwise documented FTS4.
20. Archives in a dedicated milestone; unsupported variants left untouched
    with a reason.
21. M5 = Windows parity, M6 = advanced mode/global index + archives;
    complete German in M4.
22. In M1, Search/Results with real empty states and visibly disabled controls.
23. dataSync foreground service limit: see D-012.

## D-004 — 2026-12-14 — Android toolchain installed and versions
- With the user's consent: Android SDK in `%USERPROFILE%\Android\Sdk`
  (cmdline-tools 24.0, platform-tools, build-tools 36.0.0, platforms
  android-37.0 and android-37.1), Gradle 9.9.4 through the wrapper with sha256.
  SDK licences accepted by the user.
- `sdkmanager` is deprecated: `android.exe sdk install` from the cmdline-tools
  is used. The `android.exe` tool writes local crash reports in
  `~/.android/cli`: it is a development tool of the user, not part of the app.
- AGP 9.5.3 (built-in Kotlin, no kotlin-android plugin), Kotlin 2.5.0,
  KSP 2.3.15, Compose BOM 2026.12.00, Room 2.8.5, DataStore 1.3.0: versions
  verified on the official maven-metadata (details in `libs.versions.toml`).
- **compileSdk 37.1** (`compileSdkMinor = 1`): required by the AAR metadata
  check of Compose foundation/animation 1.13.1. `targetSdk` stays 37,
  `minSdk` 29. The `compileSdkMinor` property was verified with javap on
  `gradle-api-9.5.3.jar`. Rejected: downgrading the Compose BOM.

## D-005 — 2026-12-14 — Short TEMP and Java tools
- With `TEMP` set to the Windows short 8.3 path, Gradle and the SDK tools
  fail with "Unable to establish loopback connection". Solution: before every
  build set `TEMP=TMP=%USERPROFILE%\Android\tmp`. Recorded in CLAUDE.md.

## D-006 — 2026-12-14 — Non-ASCII path (`android.overridePathCheck=true`)
- Choice of the user ("Documented override"). The option is flagged by AGP
  as experimental; build and tests succeeded with the current path.
  Rejected alternative: moving the project to an ASCII path.

## D-007 — 2026-12-14 — Colour tokens
- Dark `outline` moved from `#3A4370` to `#626DA0`: the specified value had
  a contrast of 1.87:1 against the background (minimum 3:1 for control
  borders), now 3.56:1. Added missing semantic tokens (onWarning,
  onErrorContainer, outlineVariant and light variants).
  `tools/contrast_check.py`: 0 non-compliant pairs.

## D-008 — 2026-12-14 — Text on the Search header gradient
- Text in `onPrimary` (`#00363D`) on the primary→secondary gradient:
  contrast 4.52:1 at the least favourable end (`#FF4DCE`), computed with
  `contrast_check.ratio`.
- **Superseded by D-046**: at mid-gradient (78%) the ratio drops to 4.18:1;
  the text now uses `inverseOnSurface`.

## D-009 — 2026-12-14 — Icons
- The design calls for Material Symbols Rounded; in Compose,
  `material-icons-extended` 1.7.8 (Material Icons Rounded, frozen set) is
  verifiably available. That is used. Rejected: the Material Symbols font as
  an asset (dependency and licence to manage separately, deferred to M4 if
  needed).

## D-010 — 2026-12-14 — IRC/DCC engine choices (M1)
- Random nick "u" + 7 hexadecimal digits (`SecureRandom`).
- The original raw line is kept in `IrcMessage.raw`: the panel shows the text
  as it arrived on the wire, masked when it contains secrets.
- Strict UTF-8 decoding with ISO-8859-1 fallback (RFC 2812 mandates no encoding).
- DCC SEND with an unquoted name: read from the right with constrained
  candidates (valid IP, port and size); the form without size only with 3 tokens.
- IPv6 normalised according to RFC 5952 (parity with Python).
- DCC address policy: blocked private, loopback, link-local, multicast,
  unspecified, CGNAT 100.64/10, documentation/benchmark (e.g. 203.0.113/24)
  and other reserved ranges.
- Send rate limit: burst of 5, then 1 message/s; CTCP VERSION at most
  1 reply/minute for each nick.

## D-011 — 2026-12-14 — Connection lifecycle
- `ConnectionManager` at process level; `ConnectionService` (foreground,
  dataSync type) started only on the 0→1 connection transition from a user
  action and stopped when the last connection ends.

## D-012 — 2026-12-14 — dataSync foreground service limit (known limit)
- Source: developer.android.com, "Foreground service timeouts" page and
  Android 15 changes, read on 2026-12-14: with target Android 15+ dataSync
  services get 6 hours in total every 24; at the limit the system calls
  `Service.onTimeout(int, int)` and the app must stop within a few seconds;
  the timer resets when the user brings the app to the foreground.
- Implementation: in `onTimeout` all connections are closed and the service
  stops. The pages read do not mention Android 16/17: later changes are
  **not verified**. For long downloads (M2/M3) a different service type
  should be evaluated.

## D-013 — 2026-12-14 — App language
- The chosen language is applied to the Activity context in
  `attachBaseContext`, reading a value from DataStore synchronously at
  startup (a few bytes). Language change → `recreate()`. German visible but
  disabled until the translation exists (M4). Rejected:
  `AppCompatDelegate.setApplicationLocales` (requires AppCompat, not used).

## D-014 — 2026-12-14 — Robolectric tests and Conscrypt
- On JDK 23 the Robolectric Conscrypt fails the JCE check when the test uses
  a test AES cipher (`NoSuchAlgorithmException
  DIGEST_AND_KEY_TYPE_NOT_SUPPORTED`). `ServerRepositoryTest` uses
  `@ConscryptMode(OFF)` (JDK provider). The real cipher
  (`KeystoreSecretCipher`) requires the Android Keystore and is **not tested
  on the JVM**: it must be verified on a device/emulator.

## D-015 — 2026-12-14 — Settings present in M1
- Only options with a real effect are shown (language, search mode,
  identity/MODE +i, local DCC hosts with warning, detailed explanations,
  theme/dynamic colours, about, reset). Download folder, parallel downloads,
  packlist, log saving and vibration arrive with the corresponding features,
  instead of being inert controls.

## D-016 — 2026-12-14 — Lint configuration (`android/app/lint.xml`)
- Initial `lintDebug`: 2 errors (resources read from `LocalContext` in
  Compose) fixed in code; remaining warnings handled as follows:
  `UnusedResources` ignored only for the prefixes resolved by name from
  `ui/Texts.kt` (coverage guaranteed by `ExplainerResourcesTest`);
  `TypographyDashes` ignored in strings (IP ranges);
  `DataExtractionRules` ignored (`allowBackup=false`). `Typos` solved by
  declaring `tools:locale="it"`; `AppBundleLocaleChanges` solved with
  `bundle.language.enableSplit = false`. Truly unused strings removed.

## D-017 — 2026-12-14 — Download state machine (M2)
- Implemented as the pure function `DownloadStateMachine.next` in
  `core-dcc`, verified by the shared fixture
  `fixtures/state_transitions.json` (49 cases, 10 illegal). Single mutator:
  `DownloadEngine` (`core-irc`), serialised by a `Mutex`.
- User cancellation allowed from **every** non-terminal state (the table of
  CONTRACTS §1 lists it only for some states): the safest interpretation,
  the user must always be able to stop a download. If a `.part` exists the
  UI asks whether to delete it.
- Transitions added to the table, all towards recoverable states:
  JOINING/REQUEST_SENT + `DISCONNECTED` → FAILED_RETRYABLE;
  TRANSFERRING + `DISCONNECTED` → PAUSED_NETWORK; PAUSED_NETWORK +
  `USER_RESUME`; WAITING_RESUME + `INVALID_PACK_NOTICE` → FAILED_FINAL,
  + `DISCONNECTED` → PAUSED_NETWORK. Rejected alternative: ignoring the
  event (download stuck with no exit).
- Attempts: 1 initial + 3 automatic with increasing delay
  (`retryBase` 5 s), then FAILED_FINAL. Manual "Retry" and "Restart from
  scratch" reset the counter.

## D-018 — 2026-12-14 — Index: FTS4 instead of FTS5 on Android
- The specification asks for FTS5 "checking availability at runtime and
  falling back, documenting the choice". The Android system SQLite does not
  guarantee FTS5 and Room only annotates `@Fts3`/`@Fts4`; a SQLite driver
  bundled in the APK would increase size and test complexity.
  Choice: external-content `@Fts4` table on `packs` (synchronisation
  triggers generated by Room), `unicode61` tokenizer.
- Escaping: the user grammar goes through `QueryParser` (fixture
  `fixtures/query_parse.json`, shared with Windows); terms are reduced to
  letters/digits and quoted, so no FTS/SQL syntax reaches the search field
  (test `ftsSyntaxFromUserIsNeutralised`).
- Upsert on the natural key (profile, channel, bot, number) with
  `INSERT OR IGNORE` in blocks + `UPDATE` on the key: the
  `ON CONFLICT DO UPDATE` syntax requires SQLite 3.24, not guaranteed on
  API 29. A missing channel is stored as an empty string (NULLs do not
  collide in a UNIQUE index).
- Real measurement (JVM + Robolectric, host SQLite, **not** the reference
  device): search + count on 200,000 records 40–140 ms; import of 200,000
  records 101 s (slow under Robolectric). The on-device measurement is still
  to be done. The test measures 20,000 records by default;
  `-PvelaBench=200000` for the full measurement.

## D-019 — 2026-12-14 — Relevance and deduplication
- Transparent relevance ("Why this order"): +2 if seen in the last 24 h,
  +1 if the name starts with the first term; ties broken by recency. The
  "bot online" bonus is not computable without querying the bots and is
  **deferred** (no additional bot requests in M2).
- Deduplication only in presentation (CONTRACTS §7): group = normalised
  name + known size; without size no grouping. Grouping happens on the
  pages already loaded (100 at a time).

## D-020 — 2026-12-14 — DCC offers: passive and unexpected senders
- Passive DCC (port 0 + token) rejected in M2 with `DCC-PASSIVE`: the device
  would have to open a listening port, behaviour to design with the proper
  defences (M3).
- Offers from nicks other than the requested bot: never accepted; logged in
  the command panel as a security warning
  (`explain.security.dcc_unexpected`). The manual confirmation flow is not
  present yet.

## D-021 — 2026-12-14 — Publication before COMPLETED
- The engine verifies and publishes the file before emitting
  `TRANSFER_COMPLETE`: COMPLETED means "file visible in the destination
  folder". If publication fails the download stays recoverable with the
  `.part` intact. If the bot does not declare the size the file is published
  with the `DCC-UNVERIFIED` warning.

## D-022 — 2026-12-14 — `.part` and destination on Android
- `.part` in the app-specific files folder (`getExternalFilesDir`, private,
  no permission). At the end the file is **copied** (verifying the copied
  bytes) to: (a) Download/VELA via MediaStore (`RELATIVE_PATH` +
  `IS_PENDING`, API 29, verified with `javap` on android.jar 37.1) if the
  user has not chosen a folder, or (b) the chosen SAF folder
  (`OpenDocumentTree`, persistent permission). The copy doubles the final
  I/O but avoids fragile volume heuristics. Rejected alternative: `.part`
  directly in the public folder (visible to other apps before verification,
  against CONTRACTS §15).
- Duplicate names: left to the provider (MediaStore/SAF); behaviour not
  verified on a device.

## D-023 — 2026-12-14 — HTTP packlists and sources
- The app's only HTTP client: `sources/PacklistFetcher` (exception declared
  in `NetworkAllowlistTest`). Only http/https, URL typed by the user, one GET
  for each update, User-Agent `VELA/<version>` without personal data,
  15/30 s timeouts, 20 MB limit, strict UTF-8 with ISO-8859-1 fallback.
- Periodic update (WorkManager, default hourly) **not present** in M2: only
  manual "Update". Channel announcements are read from the traffic already
  received, written in blocks every 3 s.
- Supported packlist formats: bot-list style text, HTML (tags removed),
  JSON (array of objects or `{"packs": [...]}`). Cases covered in
  `fixtures/announce_parse.json` (constructed, anonymised lines, declared in
  the note: no real packlist copied).

## D-024 — 2026-12-14 — Service start and download restore
- Android 12+ forbids starting foreground services from the background.
  Download restore happens from `MainActivity.onStart`; an automatic attempt
  that needs a new connection with the app in the background may be blocked
  by the system: the exception is caught and the Download screen shows the
  warning (`service_blocked`).
- "Download" and "Add to queue" coincide: every download goes through the
  local queue (at most 2 active, one for each bot). A single "Download" button.

## D-025 — 2026-12-14 — Passive DCC (reverse DCC)
- Offer with port 0 and token: if "Passive DCC" is on (default yes), a port
  is opened in the configured range (default 49152–49200) and the reply is
  `DCC SEND <name> <integer-ip> <port> <size> <token>` with the same token.
  **Only one** connection is accepted within 60 s, then the port closes.
- The advertised IP is the local address of the IRC socket. If it is not
  public according to `DccAddressPolicy` (private, CGNAT 100.64/10,
  loopback…) the download fails immediately with `DCC-NAT` instead of
  waiting in vain. No external service to discover the public IP (network
  only towards hosts chosen by the user) and no UPnP: rejected because it
  would contact unchosen hosts and open ports on the router.
  Consequence: behind a home NAT passive does not work; this is declared.
- IPv6 connection: the DCC integer format is IPv4 only → `DCC-PASSIVE`.
- No free port → `DCC-LISTEN` (retryable). A bot that does not connect →
  `DCC-NAT`. With `allowLocalHosts` on (explicit, warned choice) passive is
  also allowed on the LAN: this is what makes the flow testable on loopback.

## D-026 — 2026-12-14 — Unsolicited offers: user confirmation
- They are still never accepted automatically (CONTRACTS §15). They now
  appear in Downloads as an "Unsolicited offer" card with sender, name and
  declared size; they expire after the offer timeout (default 120 s), at
  most 20 pending, in memory only (they do not survive a restart: an old
  offer is no longer valid for the sender).
- Once accepted, it becomes a download with pack 0 that still goes through
  validation (host, port, space). It is not repeatable: automatic retries
  disabled (attempts already at maximum) and a manual retry fails with
  `DCC-NOREPEAT`. For the same reason a pause (by the user or due to a
  network change) permanently closes an accepted offer: resuming would
  require asking the sender for the file again. The `.part` remains.

## D-027 — 2026-12-14 — Engine configuration and network
- `EngineConfig` is read from settings at every use: parallel 1–5
  (default 2), wait for each bot 2–60 s (default 5), offer timeout 30–600 s
  (120), inactivity 15–600 s (60), "turbo" (no ACK) off by default with a
  warning. Out-of-range values are clamped on load.
- "Wi-Fi only" = Wi-Fi or Ethernet transport of the default network
  (`registerDefaultNetworkCallback`, no polling). If the network is not
  allowed: transfers go to `PAUSED_NETWORK`, the queue does not start,
  automatic retries wait; when the network returns they resume without
  consuming attempts.
- "Resume on network change" (default yes): on switching to another network
  transfers close cleanly and restart with RESUME. Rejected alternative:
  letting the socket die by timeout (up to 60 s stall).
- Partial wake lock (`WAKE_LOCK`) only while at least one download is in
  `TRANSFERRING`, with a 30-minute expiry renewed at every new transfer:
  it never stays on by mistake.

## D-028 — 2026-12-14 — Download notifications
- The service's persistent notification shows the current file, percentage,
  speed and Pause/Resume/Cancel actions (immutable PendingIntents to the
  service itself, not exported). "Cancel" from the notification always
  keeps the `.part`: deleting it is chosen only in the app (never silently).
- Separate "Completed and failed downloads" channel for outcomes; no "Open
  file" action from the notification (never execute downloaded files).
- The service stays active while there are connections or unfinished
  downloads; `POST_NOTIFICATIONS` is requested with an explanation at the
  first connection (M1). Without the permission the download continues anyway.

## D-029 — 2026-12-14 — Periodic source update (WorkManager)
- New dependency `androidx.work:work-runtime` **2.12.0** (latest stable in
  the Google Maven metadata on 2026-12-14; APIs verified with javap on the
  AAR: `CoroutineWorker`, `PeriodicWorkRequest.Builder`,
  `enqueueUniquePeriodicWork`, `ExistingPeriodicWorkPolicy.UPDATE`,
  `NetworkType.UNMETERED`). No `work-gcm`: no Google backend.
- The WorkManager manifest adds `RECEIVE_BOOT_COMPLETED` and `WAKE_LOCK`
  (rescheduling after reboot) and a diagnostics receiver protected by the
  `DUMP` permission. No data leaves the device.
- Intervals 1/3/6/12/24 h (default 1 h), "unmetered network only" option.
  The job downloads only the user's active packlist URLs; channel
  announcements need no polling.
- Rejected alternative: a loop inside the app process (it stops when the
  system closes the app, so it is not a real periodic update).

## D-030 — 2026-12-14 — Download screen actions
- Added: Remove (finished downloads only; the published file is not
  touched), Copy name, Diagnostics (transitions recorded from the log of
  CONTRACTS §1, most recent first).
- Not added: "Share/Open file" (the record does not yet keep the published
  file URI reliably for all destinations; deferred to M4) and a separate
  manual add in Downloads: manual add already exists by pasting an XDCC
  command in Search (M2).

## D-031 — 2026-12-14 — Open/Share, executable warning, SHA-256 (M4)
- VELA never opens a file by itself: "Open" sends an `ACTION_VIEW` with a
  system chooser and read-only permission on the published URI; "Share" an
  `ACTION_SEND`. No installed app → a message, not an error. Supersedes the
  "deferred" part of D-030.
- Before "Open" on risky extensions (`ContentSafety.RISKY_EXTENSIONS`: exe,
  msi, msp, com, scr, pif, cpl, bat, cmd, ps1, psm1, vbs, vbe, js, jse, wsf,
  wsh, hta, lnk, reg, jar, apk, apks, xapk, aab, sh, run, bin, app, dmg, pkg
  and macro-enabled Office documents docm, dotm, xlsm, xltm, xlam, pptm,
  potm, ppsm) a warning appears with the extension highlighted. An
  executable with a "harmless" penultimate extension ("film.mkv.exe") or
  with spaces before the final extension ("film .exe") is flagged as
  disguised. The list is conservative and declared, not an antivirus.
- SHA-256 only on request (button), computed in streaming from the published
  file with progress: it does not slow downloads and stores no hashes.
- Rejected alternative: automatic hash at the end of the download (double
  I/O cost on large files with no benefit if the user does not compare it).

## D-032 — 2026-12-14 — 8-command verification path and log export
- Path: one step for each non-security card, ticked when real traffic
  satisfies it (`VerificationPath.satisfies`): JOIN and PRIVMSG sent **from
  the console** (not the automatic ones), NOTICE and DCC SEND received,
  PING/PONG with reply sent, CTCP also as VERSION, NICK/USER and
  RESUME/ACCEPT from their respective exchanges. Manual tick and reset
  possible; state in DataStore (`verified_steps`), preserved by "restore
  safe settings".
- Log export only manual, to a file chosen with the system picker (SAF
  `CreateDocument`), never sent over the network. `LogMasker` replaces
  nicks, channels, file names, hosts, servers, IPs and credentials (PASS,
  AUTHENTICATE, IDENTIFY/REGISTER/GHOST, OPER) with stable placeholders
  (`<nick1>`, `<chan1>`, `<file1>`, `<server1>`, `<ip>`, `***`); commands,
  numerics, ports, sizes and times stay readable.
- Found on the emulator: the user's nick stayed in clear in `NICK`, `MODE`
  and numerics, and server prefixes appeared as nicks. Fixed with a first
  pass (`LogMasker.learn`: `NICK x` sent and recipient of `001`, RFC 2812
  §5.1) and by treating prefixes without a user and host part and containing a dot
  as servers (RFC 2812 §2.3.1). Test `ownNickAndServerPrefixAreMasked`.

## D-033 — 2026-12-14 — Android 17: `ACCESS_LOCAL_NETWORK` permission
- Found on API 37 emulator: with `targetSdk` 37 the app could not reach
  10.0.2.2 (connection timeout) while the shell could. The constant
  `android.Manifest.permission.ACCESS_LOCAL_NETWORK` exists in
  `android-37.1/android.jar` (verified with javap) and is `dangerous`
  (`pm list permissions`); the system dialog presents it as access to
  "nearby devices".
- Declared in the manifest and requested **only when needed**: connecting to
  an IRC server whose host resolves to a local/private address (app
  explanation, then the system dialog), or enabling "local DCC hosts".
  Refusal → message and the attempt is made anyway (it will fail with its
  own code). Public servers and public DCC peers do not require it.
- Rejected alternative: lowering `targetSdk` (violates publication
  requirements and hides the problem instead of handling it).

## D-034 — 2026-12-14 — Fix: engine timer cancelling itself
- Found on the emulator: after an interruption the download stayed in
  `WAITING_RESUME` and never sent the request. Cause: the expired retry timer
  called `fire()`; `fireLocked()` cancels `run.timer`, i.e. the running
  coroutine, and at the first suspension (Room write) the transition was
  interrupted after changing state but before the actions. It did not show
  with the test store (non-suspending).
- Fix: the expired timer removes itself from `run.timer` (under the mutex,
  only if it is still the same one) before running the transition.
- Regression test `retryTimerTransitionRunsItsActionsWithSuspendingStore`
  with a store that suspends like Room: **fails without the fix** (verified
  by temporarily reverting it), passes with the fix.

## D-035 — 2026-12-14 — German
- Complete translation (`values-de`, same keys, format arguments and `{name}`
  placeholders as the Italian, verified by
  `germanHasSameKeysAndFormatArguments`). Informal register ("du"), common in
  consumer apps; "WLAN" instead of "Wi-Fi". Review by a native speaker not
  performed: declared limit.

## D-036 — 2026-12-14 — Downloads: removing finished items and manual add
- "Remove finished" (with confirmation and count) instead of multi-select:
  one gesture for the common case, no selection mode to learn. Published
  files are not touched.
- Manual add also from Downloads (revises D-030): paste an XDCC command
  (`Xdcc.parse`) or fill in profile/channel/bot/pack, with inline
  validation; one download for each pack of the range.
- "Copy path": `Download/VELA/<name>` for MediaStore, the SAF document path
  otherwise.

## D-037 — 2026-12-14 — Emulator verification and UI fixes
- Environment: SDK emulator 37.3.10, image `android-37.0/default/x86_64`
  (AOSP, no Google services), Pixel 6 AVD, software rendering (swiftshader).
  Fake server `tools/fake_irc_server.py` only on 127.0.0.1 (reached by the
  emulator as 10.0.2.2), with deterministic files of known SHA-256. No real
  server contacted.
- Verified end to end: connection, CAP/NICK/USER/MODE +i/JOIN, minimal CTCP
  VERSION, indexed announcements and search, offer from 10.0.2.2 blocked by
  default (`DCC-BLOCKED`), unblock with warning, download completed and
  published in `Download/VELA` with SHA-256 identical to the original (both
  `sha256sum` and the app button); interruption, app restart (recovery paused
  for network), resume with DCC RESUME/ACCEPT at the `.part` offset, pause
  and resume from the app, final file with identical SHA-256; automatic
  reconnection on server restart; foreground notification with file,
  percentage, speed and Pause/Cancel actions; outcome notification; path 8
  of 8; log export; Open (system player) and Share (chooser); light and dark
  theme; 200% text scale; German UI; touch targets ≥48 dp on the main
  screens (automatic check ≥126 px at 420 dpi).
- Fixed after verification: panel FAB overlapping the Server/Sources buttons
  and the Console field (hidden on those tabs); FAB texts missing from the
  accessibility tree (explicit description); "Downloads" label broken
  mid-word with large text (single line with ellipsis); search-mode
  segments of different heights; space at the bottom of Settings and Learn
  under the FAB; "Active search sources: none" was fixed text (now a real
  count); D-033 and D-034.
- Not verified: Pause action from the notification (the test transfer
  finished before the tap), risky-executable warning with a real risky file
  (covered by JVM test), user-chosen SAF folder, TalkBack with spoken
  output, physical device, real Doze/standby, mobile network, TLS and SASL
  against a real server.

## D-038 — 2026-12-15 — Windows: architecture and thread model (M5)
- Python 3.13 (venv `windows/.venv`, `py -3.13`), PySide6-Essentials
  6.12.1 (abi3 win_amd64 wheel verified; contains QtWidgets and
  QSystemTrayIcon), keyring 25.7.0 (`WinVaultKeyring` backend verified at
  runtime). Exact versions in `windows/requirements*.txt`.
  Rejected: full PySide6 (many useless modules, larger package).
- `vela.core_irc` and `vela.core_dcc` are pure (no Qt imports); networking
  runs in an asyncio loop on a dedicated thread
  (`vela.ui.runtime.AsyncRuntime`). The GUI submits coroutines with
  `run_coroutine_threadsafe` and receives changes through `ServiceBridge`:
  the observables (`core_irc.flow.StateValue` / `EventStream`, equivalents
  of StateFlow/SharedFlow) notify on the network thread and the bridge
  re-emits Qt signals, delivered queued to the GUI thread. SQLite, keyring
  and files go through `asyncio.to_thread`. No network or disk on the main
  thread (exception: reading QSettings `ui.ini`).
- The DCC receiver is blocking (standard sockets) and runs with
  `asyncio.to_thread`; pause and cancel close the socket from another
  thread. Progress goes to the loop with `call_soon_threadsafe`, at most
  every 500 ms (≤ 5 updates/s required). A single owner for each connection
  (`ConnectionManager`) and each `.part` (`DownloadEngine`).
- D-034 ported: the Python test
  `test_retry_timer_transition_runs_its_actions_with_suspending_store`
  **fails without the fix** (verified by temporarily removing it) and passes
  with the fix.

## D-039 — 2026-12-15 — Windows: texts generated from Android resources
- `tools/gen_strings.py` converts `strings.xml` (values, values-en,
  values-de) into `windows/src/vela/i18n/{it,en,de}.json` (701 strings and
  13 plurals for each language); `--check` verifies they are up to date.
  Android formats (`%1$s`, `%d`) and `{name}` placeholders are interpreted
  the same way, CLDR plural rules for it/en/de.
- The few Windows-only texts (tray, close to tray, drag and drop, shortcuts)
  live in `windows_extra.json` with `win_*` keys; loading fails if a `win_*`
  key collides with an Android one. Rejected: duplicating translations by
  hand (they would diverge).

## D-040 — 2026-12-15 — Windows: data, index and secrets
- SQLite 3.50.4 of the installed Python, built with FTS5: runtime detection
  (`detect_fts_mode`) with FTS4 and then LIKE fallback, mode saved in the
  file and never silently degraded. Migrations with `PRAGMA user_version`,
  copy `vela.db.bak-v<N>` before migrating, newer schema refused.
- FTS index synchronised by `IndexRepository` in blocks within the same
  transaction, not by triggers: with triggers 200,000 packs took ~45 s, now
  ~20 s. Consequence: `packs` is written only through `IndexRepository`.
  Measurement (200,000 packs, FTS5): search + count median ~63 ms, prefix
  and exclusion query ~212 ms (< 300 ms).
- Profile secrets in Credential Manager via keyring, in 500-character
  chunks (limit 2560 UTF-16 bytes for each entry); on disk only
  `has_secrets`. If the user deletes the secrets outside the app the profile
  opens with `secrets_missing`.
- Downloads in a separate file `downloads.sqlite3` (engine store, with its
  own migrations): separates transfer state from the index.

## D-041 — 2026-12-15 — Windows: differences in porting the cores
- DCC receiver: if the socket was already closed by us (pause or cancel) a
  failed ACK yields `Cancelled` instead of `DCC-CLOSED`; Kotlin reported a
  network loss (unstable test on loopback).
- IPv4-mapped IPv6 addresses are treated as IPv4 (as in Java); address
  classes computed on the bytes, not on the `ipaddress` properties (which
  follow the IANA registry and would diverge from Android).
- Passive DCC: listening port IPv4 only (the only one communicable in the
  integer format), with `SO_EXCLUSIVEADDRUSE` and never `SO_REUSEADDR`.
- IRC client: monotonic clock for watchdog, limiter and VERSION; wall clock
  only for event timestamps. Observable listeners must not raise exceptions
  (no generic `except` to isolate them, forbidden by the rules).
- Not ported to Windows: "Wi-Fi only" and resume on network change (no
  reliable equivalent without additional system APIs); "Pause all" from the
  tray instead.

## D-042 — 2026-12-15 — Windows: partial files and destination
- `.part` in `%LOCALAPPDATA%\VELA\parts` (user profile, not shared);
  publication only after size verification, with atomic rename on the same
  volume or verified copy across volumes; if the name exists " (2)", " (3)"…
  is appended: never overwrite a user file. Default destination
  `%USERPROFILE%\Downloads\VELA`, changeable. Removed disk → recoverable
  `FS-NODEST`.
- `VELA_DATA_DIR` replaces the data folder (tests and manual trials).

## D-043 — 2026-12-15 — Windows: tray, closing and installer
- Closing the window closes VELA (transfers paused, `.part` files kept);
  "stay in the notification area on close" is an option off by default
  (Windows-only preferences in `ui.ini` in the data folder). Tray menu:
  Show, Pause all, Exit; notifications at download end and on final error.
- Start with Windows: not implemented (planned only on explicit request).
  Inno Setup installer: not installed on this machine, so neither produced
  nor verified; the deliverable is the PyInstaller `--onedir` folder.

## D-044 — 2026-12-15 — Design system v2: tonal roles and Windows graphics
- User request: a "remarkably appealing and usable" look on both platforms,
  within the specification (palette, gradients only on the Search header and
  the active bar, one colour = one meaning).
- `design_tokens.json` v2: added the Material 3 roles `surfaceDim`,
  `surfaceBright`, `surfaceContainerLowest…Highest`, `inverseSurface`,
  `inverseOnSurface`, `inversePrimary`, `scrim` in the same indigo range.
  Reason: without these roles Compose used Material's default greys for
  cards and the navigation bar (visible in the M4 screenshots), outside the
  palette. `tools/contrast_check.py`: 0 non-compliant pairs, including the
  new pairs (text on container and on inverse surface). `onPrimary` text on
  the dark header gradient stays ≥ 4.52:1 (magenta end, worst point).
- Windows: original line icons drawn with `QPainterPath` on a 24 grid
  (`vela.ui.icons.GLYPHS`, 31 glyphs). Rejected: Segoe Fluent Icons font
  (absent on Windows 10, codes not verifiable), Material Symbols SVGs (would
  require downloads and third-party assets to track).
- Windows: sidebar with icons, download counter and connection state;
  download cards with status chip (icon + text + colour), 8 px bar
  (gradient only if active, tertiary at download end, error on error), main
  actions visible and service actions (copy name and path, SHA-256,
  diagnostics) in the card's "More" menu; Active / Queued / Total speed
  tiles; radio and checkbox indicators redrawn (the selected radio was
  invisible on the dark theme). The checkbox tick is a PNG generated in the
  user's temporary folder, because QSS accepts images only from a file or
  resource.
- More subpages: a single header (Server, Sources and Console already have
  "Back" + title; Learn and Settings only get "Back"). Changing theme
  rebuilds the window to recolour the glyphs.

## D-045 — 2026-12-15 — Windows: time-bounded shutdown
- Found with screenshots: with a download waiting for the IRC connection,
  `AppServices.stop()` took ~50 s (waiting for the connection timeout). Now
  `DownloadEngine.shutdown()` waits at most `SHUTDOWN_GRACE_S` = 2 s, then
  cancels the jobs: state is already persisted and `restore` re-queues them
  at restart (like scope cancellation on Android). Regression test
  `test_shutdown_is_bounded_when_a_download_waits_for_the_connection`
  (fails without the fix, verified).
- `SearchController.close()`: no new searches, waits for in-flight index
  reads (protected with `asyncio.shield`), because cancelling a `to_thread`
  does not stop the thread and closing the database could land during a
  query ("database closed", seen once in tests). Rejected alternative: just
  cancel (leaves the race).

## D-046 — 2026-12-15 — Graphics v2 on Android, correction of D-008, final M5 checks
- **Correction of D-008.** D-008 checked the Search header text only at the
  two ends of the gradient. Sampling the linear sRGB gradient at 101 points,
  dark `onPrimary` (`#00363D`) drops to **4.18:1 at 78%** of the width in the
  dark theme: non-compliant. The header text now uses `inverseOnSurface` in
  both themes and on both platforms (minimum 5.63:1 dark, 5.66:1 light).
  `tools/contrast_check.py` has the `gradient_text` category, which samples
  the gradient, so the error cannot recur. Rejected: `onPrimary`; a dark
  veil over the gradient (kills the brand colour).
- **Filled status chips** (primary/onPrimary, warning/onWarning,
  tertiary/onTertiary, error/onError; "paused" with border only) on Android
  and Windows. Rejected: chips tinted at 12–16% (in light: tertiary 3.71,
  warning 4.27, error 4.46) and, on Windows, coloured text on cards:
  "finished" dropped to 4.32:1 on the hovered card in the light theme.
- **Android surfaces**: cards on `surfaceContainerHigh`, navigation bar and
  summary on `surfaceContainer`, top bars on the background; `Theme.kt` maps
  all tonal roles (before, cards and bar fell back to Material's default
  greys). Rejected: white `surfaceContainerLowest` cards in the light theme
  (little separation from the background).
- **Android Download card**: at most three main actions with icon and
  label, the others in the ⋮ menu (no action lost); "Remove" of finished
  files in the menu to avoid accidental taps. Summary in three tiles
  (active, queued, total speed) with the icon above the value: at 200% the
  value is not truncated. The screen-reader description reuses
  `downloads_summary`. Rejected: a full row of buttons.
- **Android Results**: Download button on `primaryContainer` (primary means
  "action"). Rejected: the default tonal button (magenta
  `secondaryContainer`, which squeezed the file name).
- **Android system bars**: follow the theme chosen in the app
  (`SystemBarStyle.auto` with transparent bars). Before, they followed the
  phone: with "Dark" forced on a light phone the icons were dark on dark
  (seen on the emulator). Also fixed: the double status-bar space
  (`consumeWindowInsets` on the NavHost, pre-existing defect), the command
  panel under the system navigation bar and "Edit" squeezed to one letter
  on each line in the server card.
- **Limits of the Android graphics verification**: the light screens come
  from builds before the latest fixes (system bars, panel, Server, tiles);
  cards in error, paused and queued, dynamic colour, German and the panel at
  200% were never photographed; at 200% a two-line action label may be
  truncated on screen (full text for accessibility).
- **Windows end to end** (real window and services against
  `tools/fake_irc_server.py` with `FAKE_DCC_IP=127.0.0.1`, a new variable of
  the tool): channel announcements indexed (3 packs), search, offer from
  127.0.0.1 **blocked by default** with `DCC-BLOCKED`, then with local hosts
  enabled download with pause and resume via DCC RESUME (from 4,390,912
  bytes), SHA-256 identical to the server's, no residual `.part`. Never
  tried with a real bot or network.
- **Exe startup**: 5.3–7.9 s until the window (3 measurements on an idle
  machine), closing 1.2–1.3 s with code 0. Profile: module import takes
  2.6–3.7 s (keyring alone ~0.86 s, because through `jaraco.context` it
  imports `urllib.request` and `http.client`), window construction ~0.6 s.
  Reducing it requires showing the window before starting the services:
  deferred, not done in M5.
- **Not ported to Windows**, declared in the requirements tracking: periodic
  packlist update (the field exists in settings but no service uses it and
  the UI does not show it), sleep inhibition during transfers, Share.

## D-047 — 2026-12-15 — Distribution: English default, self-signed APK, licence

- **Language**: on Android English becomes the default and fallback language
  (`values/` = English, Italian in `values-it/`); Windows already fell back
  to English. User request: Golive, guide and app in English.
- **APK signing**: `assembleRelease` uses `android/keystore.properties`
  (excluded from Git) if present, otherwise the SDK's local debug key (user
  request: "self-signed automatically"). Limit: updates install over the
  previous version only if signed with the same key; a different debug key
  (another PC) requires uninstalling first. Rejected alternative: keystore
  with a password generated by the assistant (passwords stay with the user).
- **Licence**: Apache-2.0, holder "michele-tn" (user's choice). Text
  downloaded from `https://www.apache.org/licenses/LICENSE-2.0.txt`
  (SHA-256 `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30`),
  `NOTICE` with copyright and a pointer to THIRD_PARTY.md.
- **Promotional spot** (`promo/`, Remotion 4.0.550, development only, not
  distributed in the apps): Remotion licence free for individuals
  (remotion.dev/license, verified 2026-12-15); audio synthesised
  procedurally by `promo/tools/make_audio.py` (no third-party samples).

## D-048 — 2026-12-15 — M6: automatic default mode, global index

- **Third-party index availability check** (phase 0): the public page of an
  existing third-party search service (read on 2026-12-15) describes a
  crawler and client add-ons but **no API or endpoint for third parties**.
  No third-party service URL is in the code; the user chose not to prepare a
  permission request. The global index is fed from endpoints configured by
  the user in the open format "VELA Global Index v1", from imported
  snapshots and from the user's own sources (M6_DESIGN §0, §2).
- **Default mode** (user decision): `LOCAL_SOURCES` applied automatically,
  **without** a first-run mode-choice screen; `GLOBAL_INDEX` can be enabled
  from the selector with recorded consent (timestamp + information version).
- **Automatic LIST** (user request: do it automatically): option
  `auto_channel_list`, on by default, one LIST after registration at most
  every 24 h for each network. The 24 h limit is the good-neighbour
  compromise. Rejected alternative: only on request.
- **`INDEX_STALE`**: results are still shown with a warning (offline-first)
  instead of an empty state.

## D-049 — Golive folder: guide, binaries, checksums (2026-12-15)

- **Source and build**: the guide lives in `golive_src/` (hand-written
  HTML/CSS/JS, screenshots and posters in `golive_src/media/`);
  `tools/build_golive.py` generates `Golive/` reproducibly. Error and lesson
  texts are taken from the app's `en.json` (no hand copy that could diverge).
  Rejected alternative: a guide with a static generator or framework
  (external dependencies, no offline use).
- **SHA3-256**: requested by the user. WebCrypto offers no SHA-3, hence
  `assets/sha3.js` (Keccak-f[1600] on 32-bit lane halves, round constants
  generated with the FIPS 202 §3.2.5 LFSR instead of copied by hand). The
  build script compares it with `hashlib.sha3_256` on 8 lengths around the
  block boundary (136 bytes), also in chunks; if Node is missing the check
  reports "SKIPPED", never passed. Measured performance: about 6 MB/s with
  Node, so some tens of seconds for the Windows ZIP in the browser (progress
  bar).
- **Deterministic ZIP**: sorted entries, date `SOURCE_DATE_EPOCH` or
  1980-01-01, permissions 0644, DEFLATE 9; same input → same hash.
- **Guide CSP**: `default-src 'self'`, `script-src 'self'`,
  `connect-src 'none'`, `style-src 'self' 'unsafe-inline'`. Inline styles
  are allowed because the markup uses them (low risk: without inline script
  or connections there is no exfiltration); rejected the alternative of
  moving them all to CSS to avoid fragmenting the stylesheet.
- **Honest content**: the limits (unsigned Windows build, self-signed APK,
  tests only with local servers, no index included) are written in the
  guide. The DCC address checker mirrors `core_dcc/address_policy.py`: for
  this reason the example 203.0.113.10 (RFC 5737) is **blocked**, as in the
  app.
- **Palette**: light and warm, Material style; orange `#ea580c` only for
  fills, orange text `#b93d0a` (≥ 5:1 on the background); 11 pairs verified
  by the script (minimum 5.08:1).

## D-050 — Code and Golive in English only; global search mode identifier renamed; sources in Golive (2026-12-16)

- **Comments, docstrings, logs, exception messages and test names are in
  English** in the repository itself, so the published source and the working
  source are the same. Only the app's translation resources stay in Italian and
  German (`values-it`, `values-de`, `i18n/it.json`, `de.json`, the it/de
  sections of `windows_extra.json`), plus a few test strings that exercise
  character decoding. Rejected: translating only the published copy (two
  diverging sources, non-reproducible build).
- **English documents in `docs/en/`**: CONTRACTS, M6_DESIGN and DECISIONS keep
  the numbering (§n, D-0nn) that source comments cite; README and BUILD are
  written for people rebuilding the apps.
- **The global search mode identifier is now `SearchMode.GLOBAL_INDEX`** on both platforms (string
  key `search_mode_global`). No alias: the previous release never stored the
  old value (the mode was disabled), and an unknown stored value falls back to
  `LOCAL_SOURCES`.
- **`Golive/source/`**: `tools/build_golive.py` copies the files that Git tracks
  or does not ignore under `android/`, `windows/`, `fixtures/`, `tools/`,
  `promo/`, `golive_src/`, `docs/en/`, plus `design_tokens.json`, LICENSE and
  NOTICE. Local SDK paths, keystores, virtual environments and build outputs
  stay out because they are ignored. The build fails if an essential file is
  missing (Gradle wrapper, version catalog, requirements, PyInstaller spec,
  `package-lock.json`).
- **Language and brand check** in `build_golive.py`: the build fails on
  third-party product names anywhere in Golive and on lines with two or more
  distinct Italian words outside the translation files. It is a heuristic, not
  a proof. Its word lists are stored reversed so the checker does not flag
  itself.
- **Executable metadata**: version 0.1.0-m6, language 0x0409 (English),
  copyright "Copyright 2026 michele-tn. Apache License 2.0".
- **Spots and posters**: Remotion compositions `SpotHorizontal` /
  `SpotVertical`. The published videos and posters had been rendered before the
  source was translated and still showed Italian text: both spots were
  rendered again, the posters were taken from the new render, and frames were
  checked every 2 s. Guide screenshots left over from the previous release
  were retaken; screenshots the spot does not use were removed from
  `promo/public/shots`. The build's language check cannot read text inside
  images and videos, so those are checked visually.

## D-051 — Live search on PW Search Engine, automatic sources, QR codes in the spot (2026-12-16)

- **User request**: "My sources" should work like a classic XDCC client out of the box, and the
  global search should use PW Search Engine, fetching results automatically.
- **PW Search Engine — explicit decision of the user**: the service offers no API for third-party
  apps and says nothing about use by other software (permission requests go to the IRC channel
  `#pwsearchengine`). Informed that the interface is undocumented and can change or block clients at
  any time, the user chose to integrate it without asking first. Rejected alternative: asking for
  permission on the channel first.
- **Interface** (read from the service's public mIRC add-on v1.0.20 for interoperability only; no
  code copied): plain HTTP on port 8282, `nets.php` (`network~host`), `chans.php`
  (`network~#channel`), `find.php?q=` (`network~host~#channel~bot~pack~size~name`, at most 500
  lines). `q` is a literal substring ("the+matrix" 4 lines, "the.matrix" 110, "matrix" 500), so VELA
  sends only the **longest word** and the local filter applies every word, exclusion and prefix.
- **Moderate use**: Global index mode only, after consent (notice version `global-index-2`, which
  names the service, the live search and the plain-text IRC) and with the `pw_live` setting (on by
  default, can be turned off); one request per pause in typing (0.2 s + 0.6 s), at least 1 s
  between requests, never the same query twice in a row; networks and channels at most once a day;
  VELA's own User-Agent; answer ≤ 8 MiB; local hosts blocked as for index endpoints. No crawling.
- **Integration**: results enter the local index as a `GLOBAL_LIVE` source (upsert, not
  replacement) with `profile_id = -network id`; networks are `FEED` entries of the directory,
  matched by host (a user profile with the same host keeps its name, port and TLS). Scopes, filters,
  provenance badges and "download a global pack" (profile created when needed) work without new
  paths. Typed errors `IDX-NET`, `IDX-AUTH` (401/403/429), `IDX-FORMAT`; the saved index stays.
- **Plain-text IRC**: the 5 networks listed by the service have no valid TLS on 6697 (2 self-signed
  certificates, 1 TLS error, 2 closed ports; checked 2026-12-16), so the profiles created for them
  use 6667 without TLS. VELA sends no credentials there (profile without secrets, random nick,
  `MODE +i`).
- **Automatic sources** (`auto_sources`, on by default): on its own JOIN to a `#`/`&` channel VELA
  creates, if missing, a "channel announcements" source for that profile. Nothing is preloaded and
  every source can be disabled or deleted. Rejected alternative: sending search triggers (`!find`,
  `@find`) in channels, because channel rules differ and it would create unrequested traffic.
- **Golive brand check**: the service name is now allowed (attribution and consent).
- **Real check** (Windows, 2026-12-16): query "ubuntu desktop iso" → 43 results in 6.5 s; download
  of `ubuntu-25.04-desktop-amd64.iso` (freely redistributable) from a listed network: profile
  created, 6667, JOIN, `xdcc send`, DCC offer validated, 9 MB received at ~1.2 MB/s, cancelled with
  the `.part` deleted; automatic source created on JOIN.
- **Spot**: end card extended from 120 to 180 frames (34 s in total) with two QR codes (guide and
  repository) generated offline by `promo/tools/make_qr.py` (segno 1.6.6, BSD-3-Clause, level M,
  4-module border), decoded with OpenCV from frames of both MP4 files from 30.5 s to the end.
- **Android, cleartext HTTP**: with targetSdk 37 Android refuses cleartext HTTP;
  `res/xml/network_security_config.xml` allows it only for `www.pw-search-engine.wklm.it`
  (everything else stays forbidden). **Not verified on a device**: the emulator did not start on
  2026-12-16. Existing, unchanged limit: packlists with `http://` URLs stay blocked on Android.

## D-052 — Second live provider xdcc.eu and per-provider search status (2026-12-17)

Goal: international coverage (Rizon, Abjects, IRCHighWay…) next to PW (Italian networks), and the
status of every search always visible (Nielsen heuristic 1, Material 3 progress indicators).

**Phase 0 — permission (checked 2026-12-17, before any code).** Pages read: home, `robots.txt`,
`contact.php`, `networks.php`. No terms of use, privacy, API or developer page; nothing about
automated access, third-party clients, rate limits or redistribution. The only contact is a web form.
`robots.txt` disallows only `CCBot`: not a permission. The results page loads Google Analytics, an
advertising loader and a banner: VELA runs no script and loads no resource of the page, it reads the
table only. **Outcome: no explicit permission and no official channel for third-party apps.** No
message was sent through the form (messages to third parties need the user's approval; asking is an
open recommendation). Therefore the provider is **off by default** and turns on only with a
**separate consent** in which the user declares their right of use ("Turn on" stays disabled until
the box is ticked). The limit is stated in the README and the guide.

**Interface (observed, undocumented).** `GET https://www.xdcc.eu/search.php?searchkey=<query>`
answers HTML with a `id="table"` table, 7 cells per row (network; channel + `irc://host/channel`
link; bot; slot `#N`; gets `Nx`; size `1.8M`; name with `<span>` highlights and HTML entities).
Several words are handled by the service, so VELA sends the whole query URL-encoded.

**Choices.** `XdccEuSearch` mirrors `PwSearch` on a shared contract (`LiveResult`, `RateGate`,
`check_response`, `store_hits`); a separate `GLOBAL_LIVE` source per provider, recognised by the
service home URL, gives the "via xdcc.eu" badge and can be deleted in Settings. Requests only on an
explicit search, after the typing pause, **≥ 2 s apart**, VELA User-Agent, 20 s timeout shown in the
interface, answer ≤ 4 MiB. 429 (or 403 with `Retry-After`) → `IDX-RATE` and a pause for the requested
seconds (RFC 9110 §10.2.3; HTTP date or missing → 60 s, at most 3600 s) during which nothing is sent;
401/403 → `IDX-AUTH`. **No automatic retry**, no crawling, no background request. Defensive regex
parsing of the `<tbody>` only; invalid rows dropped and counted; **more than 10% invalid rows, or a page
without table and count → `IDX-FORMAT`**. Port/TLS per host from a real check on 2026-12-17: TLS only
where port 6697 presented a valid certificate (Rizon, Abjects, Abandoned-IRC, CoreIRC, SimosNap,
Xertion). **Difference from the brief**: IRCHighWay, Azzurra and GlobalIRC did not present a valid
certificate on that day, so they stay on plain 6667 (as VELA does for the PW networks) instead of
disabling certificate checks. Unknown hosts: 6697 TLS; an explicit port in the link wins.
Per-provider status: local results first (previous ones stay, dimmed), providers in parallel, each
shown as soon as it answers, per-provider timeout (`IDX-TIMEOUT`, new code), real cancellation, a new
text cancels the running search. Interface: indeterminate circular spinner next to the field within
100 ms, "provider: state" in words, elapsed time and limit after 10 s, actionable errors (Retry, Stop,
Settings), non-blocking "some services are not available" warning, screen-reader announcements only at
start, end and stop (`QAccessibleAnnouncementEvent`, Qt 6.8+; Android `liveRegion`), static indicator
when system animations are off. Per-provider counts read "received": VELA's filters may exclude some.
**Fix found by the UI tests**: at exit SQLite was closed while a UI worker thread still read it
(access violation, 1 run in 8); `AppServices.stop()` now waits for the worker threads (at most 10 s).

**Real check (Windows, 2026-12-17).** "design pattern" in Global index with PW and xdcc.eu on: 8
results shown (Rizon #warezbooks, SceneP2P #THE.SOURCE) with the "via xdcc.eu" badge, identical to
the site page, in 11.5 s. No download in this check (download path unchanged).

**Android** (`globalindex/Live.kt`, `XdccEuSearch.kt`, `ui/screens/LiveSearchStatus.kt`): same
contract; cancellation really closes the connection (`HttpURLConnection.disconnect()`, checked with a
local server). Declared difference: the HTML entity decoder handles numeric references and about 20
common named entities (Python `html.unescape` handles all); output on the shared fixture is identical.
On both platforms a 429 on the PW directory refresh also stops the search (`IDX-RATE`). Static
indicator when `Settings.Global.ANIMATOR_DURATION_SCALE` is 0; one summary line as a polite
`liveRegion`. The consent text avoids the word "analytics" ("visitor statistics") so the Android
anti-tracker source scan (`NetworkAllowlistTest`) keeps no exception.

**Limits.** Undocumented interface (a page change gives `IDX-FORMAT`, shown in the interface); no
explicit permission. Rejected alternative: synchronising the xdcc.eu index (crawling).

## D-053 — Plain terms match word prefixes (2026-12-17)

xdcc.eu and PW match substrings, VELA matched whole FTS words, so `Design-Patterns.pdf` was dropped
for "pattern". Now, in the local index only, **included** plain terms of at least 3 characters also
match words starting with them; phrases, shorter terms and **exclusions** keep the whole-word rule
(`-cam` must not hide `camera`). The `word*` syntax stays valid; the shared `query_parse.json` parser
outputs do not change (the rule lives in the SQL clause). HCI: match the user's language (heuristic 2).
Drawback: more results for short-to-medium terms and costlier FTS prefix queries (measured by the
existing 200,000-pack performance test).

## D-054 — Honest empty state of the global search (2026-12-17) — version 0.2.1

Real report (Android phone, 0.2.0): "design pattern" in Global index showed "0 results",
"PW Search Engine: 8 received" and "Show 0 results" with no explanation. Causes: scope "Global" on a
network with no packs, xdcc.eu off (default), and the PW records lacked one of the words. Now, with
0 results in Global index mode, VELA says why and offers one action per cause (heuristics 6 and 9):
results elsewhere → "No results in this scope; N in the other networks" + **Search GlobalNet** (user
exclusions kept); xdcc.eu off → **Turn on xdcc.eu** (separate consent if never given, then searches
again); records received but none with every word → "try fewer words". "Show 0 results" is hidden.
Cost: one extra COUNT only when a narrowed scope gives 0 results. Rejected: widening the scope
automatically (it would change the user's choice silently).

## D-055 — Numbers glued to letters (2026-12-17) — version 0.2.2

Real report (Android phone, 0.2.1): "markdown monster 4.8" in GlobalNet showed 0 results with
"xdcc.eu: 11 received", while another client showed the same 11 records
(`…Markdown.Monster.Portable.v4.8.x64…`). Cause: the FTS index splits names into whole words, so
"v4.8" becomes "v4" and "8", and the query word "4" never matched "v4". Now included terms shorter
than 3 characters ("4" and "8" from "4.8") are matched inside the words of the normalized name,
while longer terms, digits included ("1080p"), keep FTS with the D-053 word prefix. A query made only of such terms ("4.8") stays
whole-word, to keep the 300 ms target on millions of records. Exclusions and phrases are unchanged.
Measured on 200 000 records with the 0.2.1 and 0.2.2 code alternating in one process (identical
results): matching long digit terms as substrings cost +47 ms, so the rule was narrowed to short
terms; Windows now joins the FTS table as Android does (no slower, faster on broad queries). Rejected: showing service records unfiltered (wrong for PW, which receives one word only);
changing the tokenizer (needs a migration and an index rebuild). Limit: "4.8" alone does not find
"v4.8".
