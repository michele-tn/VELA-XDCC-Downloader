# Changelog

Same version on Android and Windows.

## 0.2.2 — 2026-12-17

- **Numbers inside names are found**: "markdown monster 4.8" now finds
  `Markdown.Monster.Portable.v4.8.x64…`. Terms shorter than 3 characters match inside words
  ("4" in "v4"); longer terms still use the fast full-text index. Decision D-055
  (from a real report on Android). Limit: a query of numbers only ("4.8") stays whole-word.

## 0.2.1 — 2026-12-17

- **Honest empty state** in Global index mode: when nothing is found VELA says why and offers the
  fix — "No results in this scope; N in the other networks" with **Search GlobalNet**, **Turn on
  xdcc.eu** when it is off, "try fewer words" when the services sent records without all your words.
  "Show 0 results" is no longer shown. Decision D-054 (from a real report on Android).

## 0.2.0 — 2026-12-17

- **xdcc.eu live search** in Global index mode (international networks: Rizon, Abjects,
  IRCHighWay and others). Off by default; it needs its own consent, in which you declare your
  right to use the service. The whole query is sent, at most one request every 2 seconds, with
  VELA's User-Agent; "please wait" answers (429) pause the provider for the requested time and
  nothing is retried automatically. Results go to a separate "xdcc.eu" source with its own badge,
  which you can delete in Settings → Search. Decision D-052.
- **Search status always visible**: spinner next to the search field within 100 ms; one line per
  service ("waiting", "searching…", "N received", "not available", "stopped"); results usable as
  soon as the first service answers; previous results stay visible, dimmed, while new ones load;
  elapsed time and limit after 10 s; Stop and Retry; errors in plain words with cause and action;
  screen-reader announcements at start, end and stop; static indicator when system animations are
  off. Decision D-052.
- **Word-prefix matching**: plain search terms of 3 or more characters also find longer words
  that start with them ("pattern" finds "Patterns"); exclusions and phrases are unchanged.
  Decision D-053.
- PW Search Engine now honours `Retry-After` and can be cancelled like xdcc.eu.
- Windows: fixed a rare crash at exit (the database closed while a background read was still
  running).
- New error code `IDX-TIMEOUT` (a search service took too long).

## 0.1.0-m6 — 2026-12-16

- First public release: Android 10+ and Windows 10/11 x64, local sources, Global index mode with
  PW Search Engine live search, automatic channel sources, download queue with resume and
  verification, IRC command panel, English/Italian/German interface.
