> English edition of the project's M6 design document; the section numbering matches the references in the source code.

# M6 — Advanced search (global index) — shared Android/Windows design

Status: binding design for M6, 2026-12-15. Sources: the main specification
(search mode selection; continuous update of the global index database);
CONTRACTS §7, §11, §12, §13, §14, §15. Where this document and CONTRACTS
diverge, CONTRACTS prevails. Decisions and discarded alternatives: D-048
in DECISIONS.md.

## 0. Phase 0 — no third-party index API (verified on 2026-12-15)

> **Superseded by D-051 (2026-12-16)**: by explicit decision of the user the global mode also
> queries PW Search Engine live (`GLOBAL_LIVE` source). The rules below still apply to endpoints
> and snapshots.

Phase 0: no third-party index API is used or assumed; VELA defines its own
open format (§2). The third-party XDCC search service that was checked on
that date documents no public API or endpoint for other apps, so none is
relied upon. Binding consequences:

- No third-party index URL in the code, in the tests or in the defaults.
  Extracting endpoints or keys from third-party clients or addons is
  forbidden.
- The global index is fed from three channels, all chosen by the user:
  1. **an endpoint configured by the user** (manifest in the format of §2,
     served by whoever has the right to do so);
  2. **manual import** of a snapshot/delta (§2) from a file;
  3. **VELA's own crawler**: the already existing sources (announces,
     packlist URLs, files) of all the user's networks, with periodic
     updates.
- Attribution shown in the app from the manifest's `publisher`/`homepage`
  field ("Index: <publisher>"), never a fixed name.

## 1. Modes, scopes, outcomes

- `SearchMode` (CONTRACTS §12): `LOCAL_SOURCES` (default), `GLOBAL_INDEX`.
  UI labels: "My sources" / "Global index".
- `GLOBAL_INDEX` requires **explicit consent** on first selection: a dialog
  explaining what is downloaded (only from the endpoints/snapshots chosen
  by the user and from their sources), the update interval, that the size
  is shown from the manifest before the first full download, attribution,
  and how to deactivate and delete. Saved: `global_consent_at` (epoch ms)
  and `global_consent_version` (`"global-index-1"`). Without consent the
  mode does not activate.
- **User decision (2026-12-15, D-048)**: the default mode is
  `LOCAL_SOURCES` (the user's own sources), applied **automatically**, with
  no blocking choice screen on first run; `GLOBAL_INDEX` is the alternative
  that can be activated from the selector (with consent). This replaces the
  earlier "guided choice" design. Ctrl+M on Windows toggles the mode.
- Setting `auto_channel_list` (default **on**): after registering on a
  network VELA sends `LIST` and populates the directory (§4), at most once
  every 24 h per network (time stored per network); can be disabled.
- `SearchScope` (CONTRACTS §14): `SINGLE_CHANNEL`, `GLOBAL_CHANNELS`,
  `GLOBALNET`. Visible only in `GLOBAL_INDEX`.
  - `SINGLE_CHANNEL`: one channel (network + channel) chosen from the
    directory list.
  - `GLOBAL_CHANNELS`: all non-excluded channels of **one** chosen network.
  - `GLOBALNET`: all non-excluded channels of all non-excluded networks.
  - The count "N channels on M networks" is always shown before the search.
  - Scope and selection persist in the settings; changing them does not
    erase queries and filters.
- Corpus per mode:
  - `LOCAL_SOURCES`: packs from the `CHANNEL_ANNOUNCE`, `PACKLIST_URL`,
    `FILE_IMPORT` sources (as today).
  - `GLOBAL_INDEX`: packs from **all** sources, including the new
    `GLOBAL_ENDPOINT` and `GLOBAL_SNAPSHOT`, filtered by scope.
- `SearchOutcome` of the global mode: `OK`, `INDEX_MISSING` (no packs in the
  global corpus), `INDEX_UNAUTHORIZED` (no packs and the last error of a
  global source is `IDX-AUTH`), `INDEX_STALE` (there are packs but the last
  success of every global source is older than max(3 × interval, 24 h)).
  With `INDEX_STALE` the results are still shown with a warning (offline
  first: search always runs on the last valid index; decision in D-048).
  Empty states with actions: "Add endpoint", "Import snapshot", "Switch to
  My sources". Never fake results.
- Every result shows its provenance (badge: local source or publisher).

## 2. Open format "VELA Global Index" v1

Defined by VELA (no third-party format). UTF-8 JSON, optionally gzip
compressed (detected from the magic bytes `1F 8B`, not from the extension).

### Manifest (`manifest.json`)
```json
{
  "format": "vela-global-index-manifest",
  "schema": 1,
  "publisher": "Example Index",
  "homepage": "https://index.example.org/",
  "generated_at": "2026-12-15T10:00:00Z",
  "version": 42,
  "full":  { "url": "full-42.json.gz", "sha256": "<hex>", "size": 123456, "packs": 3000 },
  "delta": { "url": "delta-41-42.json.gz", "base_version": 41, "sha256": "<hex>", "size": 2345,
             "upserts": 20, "deletes": 3 }
}
```
- Relative `url`s are resolved against the manifest URL; only `http`/`https`
  and the same host as the manifest are allowed (anti-SSRF: no redirects to
  other hosts, local hosts blocked as for DCC unless the "allow local
  hosts" option is set).
- `delta` is optional (`null`/absent). `schema` other than 1 → `IDX-SCHEMA`.
- `sha256` is computed over the transferred bytes (compressed if gzip).
  `size` = transferred bytes.

### Data (full snapshot or delta)
```json
{
  "format": "vela-global-index-data",
  "schema": 1,
  "version": 42,
  "type": "full",
  "base_version": null,
  "networks": [
    { "name": "ExampleNet", "host": "irc.example.net", "port": 6697, "tls": true,
      "channels": [ { "name": "#files", "removed": false } ] }
  ],
  "packs": [
    { "network": "ExampleNet", "channel": "#files", "bot": "Bot", "pack": 1,
      "name": "File.Name.mkv", "size": 734003200, "gets": 12,
      "last_seen": "2026-12-15T09:00:00Z" }
  ],
  "deletes": [ { "network": "ExampleNet", "channel": "#files", "bot": "Bot", "pack": 7 } ]
}
```
- Natural key (CONTRACTS §7): (network, channel, bot, pack).
- `type: "delta"` requires `base_version` = installed version, otherwise
  the full is downloaded (no visible error). `deletes` only in deltas.
- Unknown fields are ignored; required fields: for packs `network`,
  `channel`, `bot`, `pack` (integer ≥ 1), `name` (non-empty); `size`,
  `gets`, `last_seen` are optional. Invalid records are discarded and
  counted; if more than 10% of the records are discarded → `IDX-FORMAT`
  and nothing is applied.
- Counts: for fulls `len(packs)` must equal the manifest's `full.packs`
  when present; for deltas `upserts`/`deletes`. Mismatch → `IDX-FORMAT`.
- Anti-bomb limits: decompressed data ≤ 1 GiB, packs ≤ 5,000,000, networks
  ≤ 1,000, channels per network ≤ 10,000, strings ≤ 512 characters
  (truncated) → beyond the limits `IDX-SIZE`.
- The `networks` feed the directory (§4); channels with `removed: true` or
  no longer present in a later full are marked removed, never deleted from
  the user's favourites.

## 3. Synchronization (CONTRACTS §11)

States per global source: `IDLE`, `CHECKING`, `DOWNLOADING`, `VALIDATING`,
`APPLYING`, `ERROR_RETRYABLE`, `ERROR_FINAL`, `DISABLED`.

1. `CHECKING`: GET of the manifest with `If-None-Match`/`If-Modified-Since`
   from the stored values. Honest User-Agent: `VELA/<version> (XDCC client; +https://github.com/michele-tn)`.
   - 304 → `IDLE`, update only `last_check_at`.
   - 200 with `version` equal to the installed one → `IDLE`.
   - 401 → `ERROR_FINAL` `IDX-AUTH`. 403 or 429 → `ERROR_RETRYABLE`
     (`IDX-AUTH` for 403, `IDX-RATE` for 429) with `Retry-After` (seconds
     or HTTP date) honoured. 5xx/network → `ERROR_RETRYABLE` `IDX-SYNC`.
     Invalid JSON or wrong `format` → `ERROR_FINAL` `IDX-FORMAT`; `schema`
     ≠ 1 → `ERROR_FINAL` `IDX-SCHEMA`.
2. `DOWNLOADING`: delta if `delta.base_version` = installed, otherwise
   full. Written to staging (temporary file in the private area). If the
   connection drops and the server answered with `Accept-Ranges: bytes` or
   `ETag`, a new attempt within the same synchronization requests
   `Range: bytes=N-` with `If-Range: <etag>`; 206 → append; 200 → restart
   from zero. At most 3 attempts per synchronization.
3. `VALIDATING`: size = `size`, SHA-256 = `sha256` (`IDX-HASH`),
   decompression with limits, schema, counts (`IDX-FORMAT`).
4. `APPLYING`: in **a single** index transaction: full = complete
   replacement of the source's packs; delta = upsert + delete. Directory
   updated in the same transaction. Failure → rollback, previous index
   intact, `IDX-SYNC`. After success: `installed_version`, `etag`,
   `last_modified`, `last_success_at`, `bytes_last`, `bytes_month` (+=
   downloaded bytes, reset on month change), and a copy of the last valid
   data is kept (`global/<source_id>/last-good.json[.gz]`) for manual
   rollback.
5. Only one synchronization active per source; "Update now" during a
   synchronization already in progress is a no-op declared in the UI.
6. Interval: 15 min / 1 h (default) / 6 h / manual. Effective minimum
   15 min. Jitter: ±min(10 min, interval/6). Backoff after a retryable
   error: max(Retry-After, min(interval, 15 min × 2^(n−1))), cap 24 h, plus
   jitter. Recovery at startup if the last check is older than the
   interval. Android: WorkManager (network constraint; "Wi-Fi only" and
   unmetered network for fulls if the user chooses). Windows: timer in the
   services loop.
7. Budget: `bytes_last`, `bytes_month` and monthly estimate (bytes_month /
   elapsed days × 30) shown in Settings → Search. Configurable monthly
   limit (0 = no limit, default 500 MB): when exceeded, full downloads are
   deferred with state `ERROR_RETRYABLE` `IDX-BUDGET` until next month or
   until "Update now" is confirmed by the user.
8. Import from file: same `VALIDATING`/`APPLYING` phases (without hash if
   there is no manifest next to the file; if the chosen file is a manifest
   with relative local data, it is used and the hash is verified).
   `GLOBAL_SNAPSHOT` source (one per imported file, renamable, removable).
9. Deactivate and delete: removes the global sources, their packs, the
   FEED-origin directory entries, the files in `global/`, resets consent;
   mode → `LOCAL_SOURCES`.

## 4. Network/channel directory

Tables (indicative names): `directory_networks(id, name, host, port, tls,
origin, excluded)` and `directory_channels(id, network_id, name, topic,
users, origin, favorite, excluded, removed_at)`. `origin` ∈ `USER`
(profiles and autojoin), `LIST` (response to LIST), `FEED` (networks of the
§2 data).

- Automatic `LIST` after registration if `auto_channel_list` is on and the
  network's last successful LIST is more than 24 h old; also on request
  ("Load channel list" button on the connected network, with confirmation).
  Parsing RFC 2812 §3.2.6/§5.1: `321` (start, optional), `322 <nick>
  <channel> <#visible> :<topic>`, `323` end. 60 s timeout without rows →
  partial end declared. At most 50,000 channels per network; optional
  minimum-users filter. Only one LIST at a time per connection.
- Filterable list, favourites, exclusions per network and channel (used by
  the scopes), `removed` channels marked in the UI.
- Automatic join on download: downloading a global result uses the server
  profile with the same host (case-insensitive comparison) and, if none
  exists, **creates one** from the directory (network name, host, port,
  TLS, random nick, no secrets, `origin = DIRECTORY`) and announces it with
  a notice. The DCC rules (local hosts blocked, unexpected offers) remain
  unchanged.

### Pack key and network mapping (binding for both platforms)

- The existing `packs` table is unchanged (unique key `(profile_id,
  channel, bot_key, pack_number)`). Packs of global sources use
  `profile_id = -directory_network_id` (negative integer): no collision
  with profiles (id > 0) and no migration of existing packs.
- `directory_networks` has `host_key` = lowercase host, **unique**: one
  network per host. Networks of user profiles (`origin USER`, `profile_id`
  column set) and those from feeds with the same host coincide (the row
  exists only once; `origin` stays `USER` if there is a profile).
- Network of a pack for scope purposes: `profile_id > 0` → network with
  `directory_networks.profile_id = profile_id`; `profile_id < 0` → network
  with `id = -profile_id`. Every network therefore has the set of pack ids
  `{-id} ∪ {profile_id if present}`. Channel compared case-insensitively.
- SQL scope filters: `SINGLE_CHANNEL` → `p.profile_id IN (network ids) AND
  lower(p.channel) = ?`; `GLOBAL_CHANNELS` → `p.profile_id IN (network
  ids)` minus excluded channels; `GLOBALNET` → no network constraint except
  excluded networks/channels. In `LOCAL_SOURCES`: `p.profile_id > 0` and
  non-global sources.
- Downloading a pack with `profile_id < 0`: profile with `host` equal
  (case-insensitive) to the network's; if absent one is created (§4) and
  linked (`directory_networks.profile_id`). The request uses that profile.

## 5. Interface

- Search: the existing mode selector is enabled; in `GLOBAL_INDEX` a scope
  row (three-way segmented control) + network/channel selector + "N
  channels on M networks" + "Exclusions…"; index status row ("Index:
  <publisher> · updated 12 min ago · 3,000 packs"; with several sources
  "<n> sources"). Provenance badge in the results.
- Settings → Search: mode; status per global source (sync state, last
  update, next check, packs, size, bytes of last update, month, estimate);
  interval; monthly limit; "Add endpoint" (URL + mandatory checkbox "I have
  the right to use this index"); "Import snapshot"; "Update now"; "Disable
  and delete global index" (confirmation).
- Sources → new section "Channel directory" (or a dedicated screen from
  More): networks and channels with filter, favourites, exclusions, "Load
  channel list".
- Windows: periodic packlist refresh of the own crawler (currently missing,
  D-046) with the same interval as the already present `periodic_sync` /
  `sync_interval_hours` settings, visible in Settings.

## 6. New error codes (CONTRACTS §8)

| Code | Class | When |
|---|---|---|
| `IDX-AUTH` | 401: user action; 403: retryable | endpoint not authorized |
| `IDX-RATE` | retryable | 429, `Retry-After` honoured |
| `IDX-HASH` | retryable | SHA-256 or size differ from the manifest |
| `IDX-SCHEMA` | user action | `schema` not supported |
| `IDX-BUDGET` | user action | monthly limit reached |
| `IRC-LIST` | retryable | LIST interrupted or timed out (partial result) |

What/cause/action texts in `strings.xml` (en/it/de), keys `err_idx_auth_*`,
`err_idx_rate_*`, `err_idx_hash_*`, `err_idx_schema_*`, `err_idx_budget_*`,
`err_irc_list_*`.

## 7. Tests (no test contacts real services)

- `fixtures/global_format.json`: cases for the data/manifest parser, run by
  both platforms.
- `fixtures/global_sync.json`: HTTP scenarios run against a local fake HTTP
  server on both platforms: new manifest (full), 304, applicable delta,
  delta with wrong base (→ full), wrong hash (→ rollback), changed schema,
  429 with Retry-After (→ backoff), interrupted and resumed download
  (Range), corrupted data (→ previous index intact), 401.
- `fixtures/channel_list.json`: 321/322/323 rows → expected channels.
- Search: corpus per mode, scope filters and exclusions, outcomes
  `INDEX_MISSING`/`INDEX_UNAUTHORIZED`/`INDEX_STALE`, consent required.
- Download from a global result: profile reuse by host, automatic profile
  creation, no duplicate creation.
