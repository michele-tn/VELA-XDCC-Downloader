"""Settings: safe defaults, reset, ranges and atomic write (CONTRACTS §15)."""

import json
from dataclasses import fields, replace
from pathlib import Path

from vela.data.settings import AppLanguage, AppSettings, SearchMode, SettingsRepository, ThemeMode, to_raw


def test_safe_defaults_when_file_missing(tmp_path: Path) -> None:
    d = SettingsRepository(tmp_path).load()
    assert d == AppSettings()
    assert not d.allow_local_dcc_hosts
    assert d.invisible_mode
    assert d.detailed_explanations
    assert d.search_mode is SearchMode.LOCAL_SOURCES
    assert not d.dynamic_color
    assert d.theme is ThemeMode.DARK
    assert not d.turbo_ack
    assert (d.max_parallel, d.same_bot_delay_sec, d.offer_timeout_sec, d.inactivity_timeout_sec) == (2, 5, 120, 60)
    assert (d.passive_dcc, d.passive_port_min, d.passive_port_max) == (True, 49_152, 49_200)
    assert (d.periodic_sync, d.sync_interval_hours, d.sync_wifi_only) == (True, 1, False)
    assert d.verified_steps == frozenset()
    assert not (tmp_path / "settings.json").exists()  # reading alone does not create a file


def test_all_android_keys_are_written(tmp_path: Path) -> None:
    repo = SettingsRepository(tmp_path)
    repo.update(lambda s: s)
    raw = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert set(raw) == set(to_raw(AppSettings()))
    assert len(raw) == len(fields(AppSettings))
    assert raw["language"] == "SYSTEM" and raw["search_mode"] == "LOCAL_SOURCES"


def test_global_nick_is_generated_once(tmp_path: Path) -> None:
    repo = SettingsRepository(tmp_path)
    nick = repo.ensure_global_nick()
    assert nick.startswith("u") and len(nick) == 8
    assert repo.ensure_global_nick() == nick
    assert SettingsRepository(tmp_path).load().global_nick == nick


def test_reset_to_safe_defaults_keeps_language_nick_folder_and_verified_steps(tmp_path: Path) -> None:
    repo = SettingsRepository(tmp_path)
    nick = repo.ensure_global_nick()
    repo.update(
        lambda s: replace(
            s,
            allow_local_dcc_hosts=True,
            language=AppLanguage.GERMAN,
            detailed_explanations=False,
            download_tree_uri="D:\\Download\\VELA",
            verified_steps=frozenset({"JOIN", "DCC_SEND"}),
            search_mode=SearchMode.GLOBAL_INDEX,
            turbo_ack=True,
            max_parallel=4,
        )
    )
    r = repo.reset_to_safe_defaults()
    assert not r.allow_local_dcc_hosts
    assert r.detailed_explanations
    assert r.search_mode is SearchMode.LOCAL_SOURCES
    assert not r.turbo_ack and r.max_parallel == 2
    assert r.language is AppLanguage.GERMAN
    assert r.global_nick == nick
    assert r.download_tree_uri == "D:\\Download\\VELA"
    assert r.verified_steps == {"JOIN", "DCC_SEND"}
    assert repo.load() == r


def test_invalid_values_fall_back_or_are_clamped(tmp_path: Path) -> None:
    (tmp_path / "settings.json").write_text(
        json.dumps(
            {
                "language": "KLINGON",
                "allow_local_dcc_hosts": "yes",
                "max_parallel": 99,
                "same_bot_delay_sec": 0,
                "offer_timeout_sec": True,
                "passive_port_min": 80,
                "sync_interval_hours": 5,
                "verified_steps": ["A", 3],
                "future_key": {"x": 1},
            }
        ),
        encoding="utf-8",
    )
    repo = SettingsRepository(tmp_path)
    s = repo.load()
    assert s.language is AppLanguage.SYSTEM
    assert s.allow_local_dcc_hosts is False
    assert (s.max_parallel, s.same_bot_delay_sec, s.offer_timeout_sec) == (5, 2, 120)
    assert s.passive_port_min == 1024
    assert s.sync_interval_hours == 1
    assert s.verified_steps == {"A"}
    # Maximum port never lower than the minimum; unknown keys kept.
    repo.update(lambda x: replace(x, passive_port_min=50_000, passive_port_max=49_000))
    raw = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert raw["passive_port_max"] == 50_000
    assert raw["future_key"] == {"x": 1}


def test_corrupt_file_gives_defaults_and_writes_leave_no_temp_files(tmp_path: Path) -> None:
    (tmp_path / "settings.json").write_text("{not json", encoding="utf-8")
    repo = SettingsRepository(tmp_path)
    assert repo.load() == AppSettings()
    repo.update(lambda s: replace(s, haptics=False))
    assert repo.load().haptics is False
    assert sorted(p.name for p in tmp_path.iterdir()) == ["settings.json"]
