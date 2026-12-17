"""Application settings with safe defaults (CONTRACTS §12, §15; port of `SettingsRepository.kt`).

Persistence in a JSON file (``settings.json``) in the injected base folder,
with the same keys as DataStore on Android. Atomic write: temporary file in
the same folder, ``flush`` + ``fsync``, then ``os.replace``. Unknown keys
present in the file (e.g. added by future versions) are kept on every write.

Tolerant reading: missing file, invalid JSON or values of the wrong type →
safe default value of the field; numbers are clamped to the allowed ranges
as on Android.

Threading: a ``threading.Lock`` serializes reads and writes; returned values
are immutable dataclasses.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import Enum, StrEnum
from pathlib import Path
from typing import Any

from vela.data.server_profile import random_nick

_log = logging.getLogger(__name__)

SETTINGS_FILE_NAME = "settings.json"
SYNC_INTERVALS: tuple[int, ...] = (1, 3, 6, 12, 24)
"""Allowed cadences for the periodic packlist refresh (hours)."""


class AppLanguage(Enum):
    """Interface language; ``tag`` None = system language."""

    SYSTEM = None
    ITALIAN = "it"
    ENGLISH = "en"
    GERMAN = "de"

    @property
    def tag(self) -> str | None:
        """BCP 47 tag of the language, ``None`` for "System"."""
        t: str | None = self.value
        return t


class ThemeMode(StrEnum):
    """Interface theme."""

    SYSTEM = "SYSTEM"
    DARK = "DARK"
    LIGHT = "LIGHT"


class SearchMode(StrEnum):
    """Search mode (CONTRACTS §12); default ``LOCAL_SOURCES``."""

    LOCAL_SOURCES = "LOCAL_SOURCES"
    GLOBAL_INDEX = "GLOBAL_INDEX"


class SearchScopeSetting(StrEnum):
    """Saved scope of the global search (same names as ``vela.data.directory.SearchScope``)."""

    SINGLE_CHANNEL = "SINGLE_CHANNEL"
    GLOBAL_CHANNELS = "GLOBAL_CHANNELS"
    GLOBALNET = "GLOBALNET"


GLOBAL_INTERVALS: tuple[int, ...] = (15, 60, 360, 0)
CONSENT_VERSION = "global-index-2"
"""Version 2 (D-051): the notice also covers the live search on PW Search Engine."""


@dataclass(frozen=True, slots=True)
class AppSettings:
    """Same fields and defaults as `AppSettings` on Android.

    ``download_tree_uri``: on Windows it holds the path of the destination
    folder chosen with the native dialog ("" = default folder).
    """

    language: AppLanguage = AppLanguage.SYSTEM
    theme: ThemeMode = ThemeMode.DARK
    dynamic_color: bool = False
    detailed_explanations: bool = True
    allow_local_dcc_hosts: bool = False
    invisible_mode: bool = True
    global_nick: str = ""
    haptics: bool = True
    save_command_log: bool = False
    search_mode: SearchMode = SearchMode.LOCAL_SOURCES
    download_tree_uri: str = ""
    # Queue and transfers.
    max_parallel: int = 2
    same_bot_delay_sec: int = 5
    offer_timeout_sec: int = 120
    inactivity_timeout_sec: int = 60
    turbo_ack: bool = False
    """"Turbo": no DCC ACK. Off by default (some bots stall without ACK)."""
    passive_dcc: bool = True
    passive_port_min: int = 49_152
    passive_port_max: int = 49_200
    # Network.
    wifi_only: bool = False
    pause_on_network_change: bool = True
    # Periodic packlist refresh (default every hour).
    periodic_sync: bool = True
    sync_interval_hours: int = 1
    sync_wifi_only: bool = False
    # Global index and scopes (M6_DESIGN §1, §3; D-048).
    global_consent_at: int = 0
    """Consent to the global mode (epoch ms); 0 = no consent."""
    global_consent_version: str = ""
    search_scope: SearchScopeSetting = SearchScopeSetting.GLOBALNET
    scope_network_id: int = 0
    scope_channel: str = ""
    global_interval_min: int = 60
    """Global index check cadence: 15, 60, 360 minutes or 0 = manual."""
    global_budget_mb: int = 500
    """Monthly limit for full index downloads; 0 = no limit."""
    auto_channel_list: bool = True
    """Automatic LIST after registration, at most every 24 h per network (D-048)."""
    pw_live: bool = True
    """Global mode: send the query to PW Search Engine and add its results (D-051)."""
    auto_sources: bool = True
    """Channels joined by VELA become announcement sources automatically (D-051)."""
    xdcceu_live: bool = False
    """Global mode: also send the query to xdcc.eu (D-052). Off by default; needs its own consent."""
    xdcceu_consent_at: int = 0
    """When the user accepted the xdcc.eu notice (0 = never): required before ``xdcceu_live`` applies."""
    verified_steps: frozenset[str] = field(default_factory=frozenset)
    """Completed steps of the verification path: progress, not a setting."""

    @property
    def xdcceu_enabled(self) -> bool:
        """xdcc.eu is queried only with the switch on and its separate consent recorded (D-052)."""
        return self.xdcceu_live and self.xdcceu_consent_at > 0

    @property
    def has_global_consent(self) -> bool:
        """Consent recorded for the current version of the notice (CONTRACTS §12)."""
        return self.global_consent_at > 0 and self.global_consent_version == CONSENT_VERSION


# Dataclass field → file key (identical to the DataStore keys of Android).
_KEYS: dict[str, str] = {
    "language": "language",
    "theme": "theme",
    "dynamic_color": "dynamic_color",
    "detailed_explanations": "detailed_explanations",
    "allow_local_dcc_hosts": "allow_local_dcc_hosts",
    "invisible_mode": "invisible_mode",
    "global_nick": "global_nick",
    "haptics": "haptics",
    "save_command_log": "save_command_log",
    "search_mode": "search_mode",
    "download_tree_uri": "download_tree_uri",
    "max_parallel": "max_parallel",
    "same_bot_delay_sec": "same_bot_delay_sec",
    "offer_timeout_sec": "offer_timeout_sec",
    "inactivity_timeout_sec": "inactivity_timeout_sec",
    "turbo_ack": "turbo_ack",
    "passive_dcc": "passive_dcc",
    "passive_port_min": "passive_port_min",
    "passive_port_max": "passive_port_max",
    "wifi_only": "wifi_only",
    "pause_on_network_change": "pause_on_network_change",
    "periodic_sync": "periodic_sync",
    "sync_interval_hours": "sync_interval_hours",
    "sync_wifi_only": "sync_wifi_only",
    "global_consent_at": "global_consent_at",
    "global_consent_version": "global_consent_version",
    "search_scope": "search_scope",
    "scope_network_id": "scope_network_id",
    "scope_channel": "scope_channel",
    "global_interval_min": "global_interval_min",
    "global_budget_mb": "global_budget_mb",
    "auto_channel_list": "auto_channel_list",
    "pw_live": "pw_live",
    "auto_sources": "auto_sources",
    "xdcceu_live": "xdcceu_live",
    "xdcceu_consent_at": "xdcceu_consent_at",
    "verified_steps": "verified_steps",
}

_RANGES: dict[str, tuple[int, int]] = {
    "max_parallel": (1, 5),
    "same_bot_delay_sec": (2, 60),
    "offer_timeout_sec": (30, 600),
    "inactivity_timeout_sec": (15, 600),
    "passive_port_min": (1024, 65535),
    "passive_port_max": (1024, 65535),
    "global_consent_at": (0, 2**62),
    "xdcceu_consent_at": (0, 2**62),
    "scope_network_id": (0, 2**62),
    "global_budget_mb": (0, 100_000),
}


def _bool(raw: dict[str, Any], key: str, default: bool) -> bool:
    v = raw.get(key)
    return v if isinstance(v, bool) else default


def _str(raw: dict[str, Any], key: str, default: str) -> str:
    v = raw.get(key)
    return v if isinstance(v, str) else default


def _int(raw: dict[str, Any], name: str, default: int) -> int:
    v = raw.get(_KEYS[name])
    value = v if isinstance(v, int) and not isinstance(v, bool) else default
    lo, hi = _RANGES[name]
    return min(max(value, lo), hi)


def _enum_by_name[E: Enum](cls: type[E], raw: dict[str, Any], key: str, default: E) -> E:
    v = raw.get(key)
    if isinstance(v, str) and v in cls.__members__:
        return cls.__members__[v]
    return default


def from_raw(raw: dict[str, Any]) -> AppSettings:
    """Build the settings from the file content, with the defaults and ranges of Android."""
    d = AppSettings()
    steps = raw.get("verified_steps")
    hours = raw.get("sync_interval_hours")
    interval = raw.get("global_interval_min")
    return AppSettings(
        language=_enum_by_name(AppLanguage, raw, "language", d.language),
        theme=_enum_by_name(ThemeMode, raw, "theme", d.theme),
        dynamic_color=_bool(raw, "dynamic_color", d.dynamic_color),
        detailed_explanations=_bool(raw, "detailed_explanations", d.detailed_explanations),
        allow_local_dcc_hosts=_bool(raw, "allow_local_dcc_hosts", d.allow_local_dcc_hosts),
        invisible_mode=_bool(raw, "invisible_mode", d.invisible_mode),
        global_nick=_str(raw, "global_nick", d.global_nick),
        haptics=_bool(raw, "haptics", d.haptics),
        save_command_log=_bool(raw, "save_command_log", d.save_command_log),
        search_mode=_enum_by_name(SearchMode, raw, "search_mode", d.search_mode),
        download_tree_uri=_str(raw, "download_tree_uri", d.download_tree_uri),
        max_parallel=_int(raw, "max_parallel", d.max_parallel),
        same_bot_delay_sec=_int(raw, "same_bot_delay_sec", d.same_bot_delay_sec),
        offer_timeout_sec=_int(raw, "offer_timeout_sec", d.offer_timeout_sec),
        inactivity_timeout_sec=_int(raw, "inactivity_timeout_sec", d.inactivity_timeout_sec),
        turbo_ack=_bool(raw, "turbo_ack", d.turbo_ack),
        passive_dcc=_bool(raw, "passive_dcc", d.passive_dcc),
        passive_port_min=_int(raw, "passive_port_min", d.passive_port_min),
        passive_port_max=_int(raw, "passive_port_max", d.passive_port_max),
        wifi_only=_bool(raw, "wifi_only", d.wifi_only),
        pause_on_network_change=_bool(raw, "pause_on_network_change", d.pause_on_network_change),
        periodic_sync=_bool(raw, "periodic_sync", d.periodic_sync),
        sync_interval_hours=hours
        if isinstance(hours, int) and not isinstance(hours, bool) and hours in SYNC_INTERVALS
        else d.sync_interval_hours,
        sync_wifi_only=_bool(raw, "sync_wifi_only", d.sync_wifi_only),
        global_consent_at=_int(raw, "global_consent_at", d.global_consent_at),
        global_consent_version=_str(raw, "global_consent_version", d.global_consent_version),
        search_scope=_enum_by_name(SearchScopeSetting, raw, "search_scope", d.search_scope),
        scope_network_id=_int(raw, "scope_network_id", d.scope_network_id),
        scope_channel=_str(raw, "scope_channel", d.scope_channel),
        global_interval_min=interval
        if isinstance(interval, int) and not isinstance(interval, bool) and interval in GLOBAL_INTERVALS
        else d.global_interval_min,
        global_budget_mb=_int(raw, "global_budget_mb", d.global_budget_mb),
        auto_channel_list=_bool(raw, "auto_channel_list", d.auto_channel_list),
        pw_live=_bool(raw, "pw_live", d.pw_live),
        auto_sources=_bool(raw, "auto_sources", d.auto_sources),
        xdcceu_live=_bool(raw, "xdcceu_live", d.xdcceu_live),
        xdcceu_consent_at=_int(raw, "xdcceu_consent_at", d.xdcceu_consent_at),
        verified_steps=frozenset(s for s in steps if isinstance(s, str))
        if isinstance(steps, list)
        else d.verified_steps,
    )


def to_raw(s: AppSettings) -> dict[str, Any]:
    """File form; as on Android the maximum port is never lower than the minimum."""
    out: dict[str, Any] = {}
    for name, key in _KEYS.items():
        v: Any = getattr(s, name)
        if isinstance(v, Enum):
            v = v.name
        elif isinstance(v, frozenset):
            v = sorted(v)
        out[key] = v
    out["passive_port_max"] = max(s.passive_port_min, s.passive_port_max)
    return out


class SettingsRepository:
    """Read/write the settings in ``<base_dir>/settings.json``."""

    def __init__(self, base_dir: Path, file_name: str = SETTINGS_FILE_NAME) -> None:
        base_dir.mkdir(parents=True, exist_ok=True)
        self.path = base_dir / file_name
        self._lock = threading.Lock()

    def _read_raw(self) -> dict[str, Any]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            data: Any = json.loads(text)
        except ValueError:
            _log.warning("settings unreadable (%s): using the safe defaults", self.path.name)
            return {}
        return data if isinstance(data, dict) else {}

    def _write_raw(self, raw: dict[str, Any]) -> None:
        fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False, indent=2, sort_keys=True)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def load(self) -> AppSettings:
        """Current settings (safe defaults if the file is missing or invalid)."""
        with self._lock:
            return from_raw(self._read_raw())

    def update(self, transform: Callable[[AppSettings], AppSettings]) -> AppSettings:
        """Apply ``transform`` and save atomically; returns the saved value (re-read and normalized)."""
        with self._lock:
            raw = self._read_raw()
            nxt = transform(from_raw(raw))
            raw.update(to_raw(nxt))
            self._write_raw(raw)
            return from_raw(raw)

    def ensure_global_nick(self) -> str:
        """Global nickname, randomly generated on first use and then stable."""
        current = self.load().global_nick
        if current:
            return current
        return self.update(lambda s: s if s.global_nick else replace(s, global_nick=random_nick())).global_nick

    def reset_to_safe_defaults(self) -> AppSettings:
        """"Restore safe default settings": keeps language, nickname, folder and verified steps."""
        return self.update(
            lambda s: AppSettings(
                language=s.language,
                global_nick=s.global_nick,
                download_tree_uri=s.download_tree_uri,
                verified_steps=s.verified_steps,
            )
        )
