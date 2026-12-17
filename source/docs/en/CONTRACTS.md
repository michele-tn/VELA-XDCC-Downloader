> English edition of the project's design contracts; the section numbering matches the references in the source code.

# CONTRACTS.md — Binding technical contracts (annex to the main specification)

Version: 1.8 — 2026-12-12, aligned with the main specification. In case of
conflict on the points covered by this annex, the annex prevails.

This annex fixes ONLY what, if interpreted freely, produces serious bugs:
the download state machine, data invariants, module boundaries and resource
ownership. Everything else is left to the engineer's implementation
freedom, to be justified in `DECISIONS.md`.

Validity: these contracts apply **identically to Android (Kotlin) and
Windows x64 (Python + PySide6)**. The shared fixtures in `fixtures/`
(JSON) must produce the same parsing, CommandExplainer and transition
results on both platforms; any divergence is a bug or a decision documented
in `DECISIONS.md`, never a silent behaviour. Where this document mentions
SAF URIs (Android), the Windows equivalent applies: a path chosen with a
native dialog and remembered, with a disk or removable medium that is no
longer present handled as a recoverable error.

Philosophy: a lightweight app, few screens, a Search → Results → Download
flow, no registration, no feature that does not serve that flow. If a
contract below conflicts with ease of use, report it in `DECISIONS.md`
instead of forcing it.

---

## 1. Download state machine (binding)

States (enum `DownloadState`):
`QUEUED_LOCAL`, `CONNECTING`, `JOINING`, `REQUEST_SENT`, `QUEUED_BOT`,
`OFFER_RECEIVED`, `TRANSFERRING`, `PAUSED_USER`, `PAUSED_NETWORK`,
`WAITING_RESUME`, `COMPLETED`, `FAILED_RETRYABLE`, `FAILED_FINAL`,
`CANCELLED`.

General rules:
- Only one component mutates state: `DownloadEngine` in the foreground
  service. The UI and repositories send commands (events); they do not
  write states.
- Every transition is recorded (previous state, event, new state,
  timestamp) in the download's diagnostic log.
- Events not expected for the current state are ignored and logged; they
  must never cause a crash or an implicit transition.
- Configurable timeouts with defaults: connection 30 s, join 30 s, wait for
  offer after request 120 s, transfer inactivity 60 s.

Transition table (state + event → new state / action):

| State | Event | New state | Action |
|---|---|---|---|
| QUEUED_LOCAL | slot free and bot free | CONNECTING | open/reuse server connection |
| QUEUED_LOCAL | user cancels | CANCELLED | remove from queue |
| CONNECTING | registered (001) | JOINING | send JOIN for the requested channel |
| CONNECTING | network error/timeout | FAILED_RETRYABLE | backoff, max 3 attempts |
| JOINING | JOIN confirmed (own echo) | REQUEST_SENT | send PRIVMSG xdcc send #n |
| JOINING | channel error (471-475, 403) | FAILED_FINAL | clear message to the user |
| REQUEST_SENT | NOTICE "queued, position k" | QUEUED_BOT | save position, update UI |
| REQUEST_SENT | CTCP DCC SEND offer from the expected bot | OFFER_RECEIVED | validate offer (see §2) |
| REQUEST_SENT | NOTICE pack nonexistent/invalid | FAILED_FINAL | no automatic retry |
| REQUEST_SENT | offer timeout | FAILED_RETRYABLE | a single new request after backoff |
| QUEUED_BOT | DCC SEND offer | OFFER_RECEIVED | validate offer |
| QUEUED_BOT | NOTICE updated position | QUEUED_BOT | update position |
| QUEUED_BOT | disconnection | WAITING_RESUME | on reconnection: re-JOIN and new request, stating that the queue position may be lost |
| OFFER_RECEIVED | validation ok, space ok | TRANSFERRING | open DCC socket or listen (passive), create/reuse .part |
| OFFER_RECEIVED | validation failed | FAILED_FINAL | log the reason, do not connect |
| TRANSFERRING | bytes received = expected size | COMPLETED | verify size, atomic rename .part → final, notify |
| TRANSFERRING | user pauses | PAUSED_USER | close socket, keep .part and offset |
| TRANSFERRING | network lost / socket closed by peer | PAUSED_NETWORK | keep .part; retry with backoff if option enabled |
| TRANSFERRING | out of space | PAUSED_USER | clear warning, never a truncated file passed off as complete |
| TRANSFERRING | user cancels | CANCELLED | ask whether to delete .part |
| PAUSED_USER / PAUSED_NETWORK | user resumes / network back | WAITING_RESUME | re-JOIN if needed, send request with DCC RESUME at the .part offset |
| WAITING_RESUME | DCC ACCEPT from the bot | TRANSFERRING | continue from the agreed offset |
| WAITING_RESUME | bot refuses resume | FAILED_RETRYABLE | offer the user: restart from scratch or cancel; never truncate .part silently |
| FAILED_RETRYABLE | retry (auto with backoff or manual) | QUEUED_LOCAL | respect attempt limit and per-bot anti-flood delay |
| any | process killed and restarted | state recovered | TRANSFERRING/REQUEST_SENT/QUEUED_BOT → PAUSED_NETWORK with .part kept; never COMPLETED without size verification |

Concurrency constraints:
- At most 1 active transfer per bot; configurable overall maximum,
  default 2. Minimum delay between requests to the same bot: default 5 s.
- Never two simultaneous XDCC requests to the same bot, even for different
  packs: the second waits in QUEUED_LOCAL.

## 2. Data invariants (binding)

- File sizes, offsets and transferred bytes: always `Long`, never `Int`.
  DCC ACKs computed on `Long` with overflow handling beyond 4 GB.
- IPs in DCC offers: accept unsigned 32-bit integer, IPv4 string and IPv6
  in square brackets; convert with tested functions, never with improvised
  parsing.
- File destination: only a SAF `Uri` with persistent permission; never raw
  filesystem paths stored in the database. Handle permission revocation and
  microSD removal as recoverable errors, not crashes.
- Volatile progress (current bytes, speed, ETA): lives in memory and is
  exposed via Flow; Room stores only state, offset at pause/completion and
  metadata. Writing to Room on every chunk is forbidden.
- File name: sanitized (no path traversal, illegal characters, reserved
  names); collisions resolved with a numeric suffix, never a silent
  overwrite. A partial file always has the `.part` extension.
- Credentials (server password, SASL, NickServ): encrypted with the Android
  Keystore, never in logs, never in the command panel (masked), never in
  plain text in the database.
- Indexed packs: every record carries source, server, channel, bot, pack
  number, name, size (nullable if unknown), detection timestamp. Data older
  than 7 days is marked "to be verified", not presented as certain.
- No fake data in production: empty lists show a real empty state.

## 3. Module boundaries and ownership (binding)

- `core-irc`: IRC socket, parser, typed events, CommandExplainer.
  No dependency on the Android UI; testable on the JVM.
- `core-dcc`: offers, transfers, resume, ACK. No dependency on Compose;
  receives streams/URIs through interfaces.
- `data`: Room, DataStore, pack search providers. Exposes Flow.
- `app`: Compose, navigation, foreground service, notifications.
- Ownership: the foreground service owns connections and transfers; the UI
  observes and sends commands. One single writer per `.part` file.
- The command panel is fed from the `core-irc` event Flow (raw command +
  decomposed fields + explanation), not by parsing logs.
- Room schema: may evolve, but only with versioned migrations and migration
  tests; `fallbackToDestructiveMigration` is forbidden in production.

## 4. What is NOT fixed (implementation freedom)

Names of internal classes, signatures of non-boundary methods, screen
structure beyond the HCI specifications of the main specification, the
choice between verified equivalent libraries, animation details within the
design tokens. Every relevant choice goes in `DECISIONS.md` with a
one-line reason.

## 5. Contract verification

- Unit tests on the transition table: every row of the table has at least
  one test; events illegal for a state are verified as ignored.
- Integration tests with a fake IRC server for: full flow, bot queue,
  resume after interruption, resume refusal, nonexistent pack, offer
  timeout, recovery after process kill (simulated).
- In the milestone report: list of transitions covered by tests and
  uncovered ones, with no silenced exceptions.

## 6. IRC connection state machine (binding)

States per network: `DISCONNECTED`, `CONNECTING`, `REGISTERING` (CAP/SASL/
NICK/USER), `CONNECTED`, `RECONNECT_WAIT`, `FAILED_FINAL`.
- Server PING → immediate PONG with the same token, in every state after
  registration; no server response within the configured timeout →
  `RECONNECT_WAIT`.
- Nick in use (433) during registration: try an alternative nick, then a
  progressive numeric suffix (max 5 attempts), then `FAILED_FINAL` with a
  clear message. Never an infinite loop of nick changes.
- Reconnection with exponential backoff and jitter (base 5 s, cap 5 min),
  reset after a successful registration; respect any ban/throttle times
  declared by the server (465/439): no reconnection before the indicated
  time, if present.
- On return to `CONNECTED`: re-JOIN only the channels required by active
  sources or by downloads in `WAITING_RESUME`, with a delay between JOINs
  (default 1 s) to avoid flooding.

## 7. Global search index (binding)

- Natural key of an indexed pack: (network, channel, bot, pack number).
  Idempotent upsert: resynchronizing the same source does not duplicate
  records and updates `last_seen_at`.
- Every synchronization is transactional per source: if it fails midway,
  the previous index remains valid and is marked with the time of the last
  success; never a half-empty index presented as up to date.
- Unseen records: `last_seen_at` older than 7 days → "to be verified"
  state; beyond 30 days → removable by pruning, only on user action or when
  the space limit is reached, never silently during a search.
- FTS5 queries with mandatory escaping of user input (no FTS/SQL syntax
  injection from the search field); user grammar (implicit AND, quotes,
  `-exclusion`, `*`) translated by a tested parser, identical on Android
  and Windows through shared fixtures.
- Deduplication at presentation time, not in storage: records stay distinct
  per source; the "same file" grouping uses normalized name + size when
  known, and is reversible by the user.

## 8. Error taxonomy (binding)

Every internal error has a stable `AREA-NNN` code (e.g. `IRC-433`,
`DCC-TIMEOUT`, `IDX-SYNC`, `FS-NOSPACE`, `NET-TLS`) used in logs, the
command panel and user messages. Mandatory classification: retryable /
final / requires user action. User messages are derived from the code via a
localized table; showing raw exceptions or stack traces in the UI is
forbidden.

## 9. Idempotency and resumption (binding)

- XDCC request: a single active request per (bot, pack); repeated taps on
  Download do not generate duplicate requests (debounce + state check in
  `DownloadEngine`).
- Completion: a download becomes `COMPLETED` only after size verification
  and atomic rename; if the process dies between verification and rename,
  on restart the `.part` is rechecked before deciding.
- Index synchronization and database migrations: re-runnable without side
  effects (idempotent) and with a pre-migration backup on Windows, a
  transaction on Android.

## 10. Shared fixtures: format (binding)

JSON files in `fixtures/`, one per area (`irc_parse.json`,
`dcc_offer.json`, `announce_parse.json`, `query_parse.json`,
`explainer.json`, `state_transitions.json`). Each case: `id`, `input`,
`expected`, `note` with the source (RFC section or anonymized real format).
The Kotlin and pytest tests read the same files; a case that passes on one
platform and fails on the other is a blocking bug for the milestone.

## 11. External index synchronization (binding)

States per source: `IDLE`, `CHECKING` (conditional manifest/header),
`DOWNLOADING`, `VALIDATING`, `APPLYING`, `ERROR_RETRYABLE`,
`ERROR_FINAL`, `DISABLED`.
- From `CHECKING`: 304/not modified → `IDLE`, updating only the check time;
  new manifest → `DOWNLOADING`; 403/429 → `ERROR_RETRYABLE` honouring
  `Retry-After` and backoff, never an immediate retry in a loop.
- `VALIDATING` verifies hash, schema and counts before `APPLYING`; any
  failure leaves the previous index active (rollback) and records an
  `IDX-*` code.
- `APPLYING` is transactional or an atomic swap: never an intermediate
  state visible to search; queries during application read the old index or
  the new one, never a mixture.
- Only one synchronization active per source; "Update now" during a
  synchronization already in progress is a no-op declared in the UI.
- Effective minimum interval 15 minutes even if the user asks for less;
  mandatory jitter on periodic checks; honest User-Agent.
- No undocumented or unauthorized endpoint in the code: synchronization
  URLs only from an official channel, the author's permission or explicit
  user configuration, recorded in `DECISIONS.md` with source and
  verification date. Phase 0: no third-party index API is used or assumed;
  VELA defines its own open format (see M6_DESIGN §2).

## 12. Search modes (binding)

Enum `SearchMode`: `LOCAL_SOURCES` (the user's own sources), `GLOBAL_INDEX`
(advanced global search mode). Rules:
- Default `LOCAL_SOURCES`; `GLOBAL_INDEX` is activated only with the user's
  explicit consent, recorded with the timestamp and version of the notice
  shown. Deactivation is always possible, with deletion of the global index
  on request.
- Changing mode does not erase compatible queries and filters; every result
  always carries its provenance (`source_id`) and the UI shows it.
- Saved searches and history record the mode; reopening them restores that
  mode.
- With `GLOBAL_INDEX` selected but the index missing/unauthorized, search
  returns a typed empty state (`INDEX_MISSING`, `INDEX_UNAUTHORIZED`,
  `INDEX_STALE`), never exceptions or fake results.
- The two engines share the `PackSearchProvider` interface and the result
  model; the UI contains no engine-specific logic beyond the selector and
  the provenance badges.

## 13. No ads, no trackers (binding, absolute)

- Forbidden on both platforms: advertising SDKs, analytics, third-party
  crash reporting, fingerprinting, advertising identifiers, pixels/beacons,
  remote A/B testing, sponsored results, affiliate links, marketing
  notifications. No exceptions for betas, distributed debug builds or
  "anonymous statistics only".
- Network allowlist: the app contacts only hosts derived from user
  configuration (IRC servers, packlist sources), the global index if
  activated by the user, and the update check if activated by the user. Any
  other host contacted is a blocking bug.
- Dependencies: mandatory audit on every addition; a dependency that
  introduces non-removable trackers/ads does not enter the project.
  `THIRD_PARTY.md` lists dependencies, licenses and audit outcome.
- Blocking tests: the list of hosts contacted in the main flows against
  fake servers equals the expected allowlist; dependency scan with no known
  advertising/analytics SDKs. Milestone report with the explicit wording
  "ads: none; trackers: none" and the outcome of the checks.

## 14. Advanced search scopes (binding)

Enum `SearchScope` for the advanced mode: `SINGLE_CHANNEL`,
`GLOBAL_CHANNELS`, `GLOBALNET`. Rules:
- The scope is part of the saved search and of the history; changing it
  does not erase queries and filters.
- `GLOBALNET` includes only networks that are active in the channel/network
  database and not excluded by the user; the count of included
  networks/channels is always shown before the search.
- The channel/network database is updated automatically with the same
  protocol as the synchronization of section 11 (manifest, conditional
  requests, validation, rollback); channels removed from the database are
  no longer joined automatically and are marked in the UI, never silently
  deleted from the user's favourites.
- Implementation: original to VELA, with no reuse of third-party scripts,
  assets or trademarks.

## 15. Security and configuration policies (binding)

- DCC: LAN/loopback/link-local/multicast/reserved hosts blocked by default
  (anti-SSRF/probing); unlocked only with the explicit switch "Allow DCC
  hosts on the local network" and a warning. IP validation after DNS
  resolution, connection to the validated IP; offers from unexpected bots
  are never auto-accepted.
- Storage: `.part` only in a private area; publication to the public
  destination only after size/write verification and atomic rename. Errors
  and pauses leave no corrupt public files.
- Archives: selective extraction of recognized audio/video only; defences
  against zip-slip and decompression bombs (size/ratio/file-count limits),
  symlinks rejected; original kept on error, password, incomplete
  multi-volume or unsupported format; deletion after extraction only if
  successful and the option is enabled.
- Identity: random nickname by default, `MODE +i` where allowed, minimal
  CTCP; every security decision produces a typed event in the explanation
  panel with the rule, the reason and the related setting.
- Settings: safe defaults, plain-language description for every dangerous
  control, restore to safe defaults in one tap. Mandatory tests: DCC offer
  with private/loopback IP blocked, DNS resolving to the LAN blocked,
  zip-slip rejected, bomb limited, `.part` not published on error.

## 16. Name, collapsible filters and results presentation (binding)

- Working name: VELA — XDCC Downloader, centralized in a branding constant
  per platform; trademark/store/domain check before publication.
- Filters never occupy more than one compact bar (≤56 dp) at rest: Filters
  button with active-count badge, removable summary chips, short sort
  control. The full sections live in a bottom sheet (phone) or side
  panel/popover (wide screens/Windows), with count preview, Reset and Show
  N results.
- Automatic collapse after applying filters or starting to scroll results;
  at least 3 result cards on the first screen with filters collapsed on the
  declared reference device.
- Mandatory UI tests: badge and chips consistent with active filters,
  removing a chip updates results, panel closable by swipe/back/Esc,
  AA contrast and targets ≥48 dp verified.
