"""Search and Results: empty states, global mode with consent, pasted command, collapsible filters, pagination.

Real index in a temporary folder (FILE_IMPORT source + ingested packs);
no server profile, so no connection starts (no network).
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from vela.data.index_repository import Source, SourceKind
from vela.data.search.announce_parser import ParsedPack
from vela.data.search.file_classifier import FileType
from vela.data.server_profile import ServerProfile
from vela.data.settings import CONSENT_VERSION, SearchMode
from vela.i18n import plural, tr
from vela.ui.context import UiContext
from vela.ui.screens.search import (
    FILTER_BAR_HEIGHT,
    ResultsScreen,
    SearchScreen,
    highlight,
    type_label,
)

_MB = 1024 * 1024


def _seed(ctx: UiContext, packs: list[tuple[int, str, int | None, str | None]]) -> None:
    """Imported-file source (profile 1, nonexistent: no connection) with the given packs."""
    idx = ctx.services.index
    sid = idx.add_source(Source(SourceKind.FILE_IMPORT, 1, "Rete", "#canale", "Bot", "", "lista.txt", True, 1))
    idx.ingest(sid, [ParsedPack(n, name, size, None, bot) for n, name, size, bot in packs], "Bot")


def _search(ctx: UiContext, qtbot: QtBot, text: str) -> SearchScreen:
    screen = SearchScreen(ctx)
    qtbot.addWidget(screen)
    screen.show()
    qtbot.waitUntil(lambda: screen._loaded, timeout=15000)
    screen.field.setText(text)
    qtbot.waitUntil(lambda: screen._ui.queried and not screen._ui.loading, timeout=15000)
    return screen


def test_highlight_escapes_and_bolds_terms() -> None:
    assert highlight("A<b>ubuntu.iso", ["ubuntu"]) == "A&lt;b&gt;<b>ubuntu</b>.iso"


def test_no_sources_shows_empty_state_with_local_mode_by_default(ctx: UiContext, qtbot: QtBot) -> None:
    screen = SearchScreen(ctx)
    qtbot.addWidget(screen)
    screen.show()
    qtbot.waitUntil(screen.empty.isVisible, timeout=15000)
    assert screen.hint.text() == tr("search_field_no_sources")
    bar = screen.mode_bar
    assert bar.mode_local.isChecked(), "automatic default mode: My sources (D-048)"
    assert bar.mode_global.isEnabled()
    assert not bar.scope_row.isVisible()
    assert screen.add_server.isVisible(), "without profiles, adding a server is suggested"
    with qtbot.waitSignal(ctx.nav.go) as sig:
        qtbot.mouseClick(screen.add_source, Qt.MouseButton.LeftButton)
    assert sig.args == ["sources"]


def test_global_mode_requires_consent_and_shows_typed_empty_state(
    ctx: UiContext, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vela.ui.screens import global_search

    screen = SearchScreen(ctx)
    qtbot.addWidget(screen)
    screen.show()
    qtbot.waitUntil(lambda: screen._loaded, timeout=15000)
    bar = screen.mode_bar
    monkeypatch.setattr(global_search, "ask_consent", lambda _p: False)
    bar.mode_global.click()
    assert ctx.services.settings.search_mode is SearchMode.LOCAL_SOURCES
    assert not ctx.services.settings.has_global_consent
    assert bar.mode_local.isChecked()
    monkeypatch.setattr(global_search, "ask_consent", lambda _p: True)
    bar.mode_global.click()
    s = ctx.services.settings
    assert s.search_mode is SearchMode.GLOBAL_INDEX
    assert s.has_global_consent
    assert s.global_consent_version == CONSENT_VERSION
    qtbot.waitUntil(screen.global_empty.isVisible, timeout=15000)
    assert bar.scope_row.isVisible()
    assert screen._ui.outcome == "INDEX_MISSING"
    assert not screen.empty.isVisible(), "in global mode the typed empty state applies"
    bar.toggle_mode()
    assert ctx.services.settings.search_mode is SearchMode.LOCAL_SOURCES


def test_pasted_command_offers_download_on_chosen_server(ctx: UiContext, qtbot: QtBot,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    screen = SearchScreen(ctx)
    qtbot.addWidget(screen)
    screen.show()
    qtbot.waitUntil(lambda: screen._loaded and not screen.loading, timeout=15000)
    screen.field.setText("/msg Bot xdcc batch 3-4")
    assert screen.pasted_card.isVisible()
    assert screen.pasted_body.text() == tr("pasted_body", "Bot", "#3, #4")
    assert screen.pasted_no_server.isVisible()
    assert not screen.pasted_download.isVisible()
    # Profile not in the database (id 999): the engine does not find the server and opens no connections.
    profile = ServerProfile(name="Rete prova", host="irc.invalid", id=999)
    monkeypatch.setattr(ctx.services.servers, "list_profiles", lambda: [profile])
    screen.reload()
    qtbot.waitUntil(lambda: not screen.loading, timeout=15000)
    assert screen.pasted_download.isVisible() and screen.pasted_download.isEnabled()
    with qtbot.waitSignal(ctx.nav.go, timeout=15000) as sig:
        qtbot.mouseClick(screen.pasted_download, Qt.MouseButton.LeftButton)
    assert sig.args == ["downloads"]
    # The search started from the pasted text ends before the services are closed.
    qtbot.waitUntil(lambda: screen._ui.queried and not screen._ui.loading, timeout=15000)
    records = ctx.services.engine.records.value.values()
    assert sorted((r.request.bot, r.request.pack, r.request.network_id) for r in records) == [
        ("Bot", 3, "999"), ("Bot", 4, "999")]


def test_live_search_shows_count_preview_and_goes_to_results(ctx: UiContext, qtbot: QtBot) -> None:
    _seed(ctx, [(i, f"Ubuntu.24.04.part{i}.iso", 700 * _MB, None) for i in range(1, 6)])
    screen = _search(ctx, qtbot, "ubuntu")
    assert screen.hint.text() == plural("search_field_hint", 5, 5, 1)
    assert screen.show_results.isVisible()
    assert screen.show_results.text() == plural("search_show_results", 5, 5)
    assert screen.preview_box.count() == 3, "preview limited to 3 cards"
    screen.focus_search()
    assert screen.field.selectedText() == "ubuntu"
    with qtbot.waitSignal(ctx.nav.go) as sig:
        qtbot.mouseClick(screen.show_results, Qt.MouseButton.LeftButton)
    assert sig.args == ["results"]


def test_results_filters_panel_preview_apply_and_chip_removal(ctx: UiContext, qtbot: QtBot) -> None:
    _seed(ctx, [
        (1, "Film.2020.1080p.ITA.mkv", 2000 * _MB, None),
        (2, "Film.2020.720p.mkv", 900 * _MB, None),
        (3, "Film.colonna.sonora.mp3", 8 * _MB, None),
        (4, "Film.sottotitoli.zip", 1 * _MB, None),
    ])
    _search(ctx, qtbot, "film")
    results = ResultsScreen(ctx)
    qtbot.addWidget(results)
    results.resize(900, 700)
    results.show()
    qtbot.waitUntil(lambda: len(results.cards) == 4, timeout=15000)
    assert results.bar.height() <= 56 and FILTER_BAR_HEIGHT <= 56
    assert results.header.text() == plural("results_count", 4, 4, "film")
    assert results.bar.filters_button.count == 0
    # At least 3 cards visible with the filters closed (CONTRACTS §16).
    viewport_h = results.area.viewport().height()
    assert sum(c.sizeHint().height() + 8 for c in results.cards[:3]) <= viewport_h

    results.open_filters()
    panel = results.panel
    assert panel.isVisible()
    qtbot.waitUntil(lambda: panel.preview == 4, timeout=15000)
    video_chip = next(b for b, f, v in panel._chips if f == "types" and v is FileType.VIDEO)
    qtbot.mouseClick(video_chip, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel.preview == 2, timeout=15000)
    assert panel.show_button.text() == plural("filter_show_n", 2, 2)
    qtbot.mouseClick(panel.reset_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel.preview == 4, timeout=15000)
    qtbot.mouseClick(video_chip, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel.preview == 2, timeout=15000)
    qtbot.mouseClick(panel.show_button, Qt.MouseButton.LeftButton)
    assert not panel.isVisible(), "the panel closes again after Show N results"
    qtbot.waitUntil(lambda: len(results.cards) == 2, timeout=15000)
    assert results.bar.filters_button.count == 1
    chips = results.bar.chip_texts()
    assert chips == [f"{type_label(FileType.VIDEO)}  ✕"]

    chip = results.bar.chips.itemAt(0).widget()
    assert chip is not None
    qtbot.mouseClick(chip, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: len(results.cards) == 4, timeout=15000)
    assert results.bar.filters_button.count == 0
    assert results.bar.chip_texts() == []


def test_results_group_same_file_details_and_download(ctx: UiContext, qtbot: QtBot) -> None:
    _seed(ctx, [
        (7, "Debian.12.iso", 600 * _MB, "BotA"),
        (9, "Debian.12.iso", 600 * _MB, "BotB"),
        (1, "Debian.11.iso", 500 * _MB, "BotA"),
    ])
    _search(ctx, qtbot, "debian")
    results = ResultsScreen(ctx)
    qtbot.addWidget(results)
    results.show()
    qtbot.waitUntil(lambda: len(results.cards) == 2, timeout=15000)
    grouped = next(c for c in results.cards if len(c.group) == 2)
    tags = [w.text() for w in grouped.findChildren(type(results.header))]
    assert plural("result_sources_n", 2, 2) in tags

    grouped.toggle_details()
    assert grouped.expanded
    command = f"/msg {grouped.group[0].row.bot} xdcc send #{grouped.group[0].row.pack_number}"
    assert command in [w.text() for w in grouped.findChildren(type(results.header))]

    assert grouped.download_button is not None
    with qtbot.waitSignal(ctx.nav.toast, timeout=15000) as sig:
        qtbot.mouseClick(grouped.download_button, Qt.MouseButton.LeftButton)
    assert sig.args == [tr("download_queued")]
    (rec,) = ctx.services.engine.records.value.values()
    first = grouped.group[0].row
    assert (rec.request.bot, rec.request.pack, rec.request.network_id) == (first.bot, first.pack_number, "1")
    assert rec.request.channel == "#canale" and rec.request.listed_name == "Debian.12.iso"


def test_results_load_more_at_end_of_scroll(ctx: UiContext, qtbot: QtBot) -> None:
    _seed(ctx, [(i, f"Serie.S01E{i:03d}.mkv", 300 * _MB + i, None) for i in range(1, 251)])
    _search(ctx, qtbot, "serie")
    results = ResultsScreen(ctx)
    qtbot.addWidget(results)
    results.resize(800, 600)
    results.show()
    qtbot.waitUntil(lambda: len(results.cards) >= 100, timeout=15000)
    assert results._ui.total == 250
    first_card = results.cards[0]
    bar = results.area.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0, timeout=15000)
    bar.setValue(bar.maximum())
    qtbot.waitUntil(lambda: len(results.cards) >= 200, timeout=15000)
    assert results.cards[0] is first_card, "cards already shown are reused"
