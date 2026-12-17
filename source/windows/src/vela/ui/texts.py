"""Localized rendering of core structured data (port of `ui/Texts.kt`).

Templates have `{name}` placeholders replaced with the real values of the
session. If a text were missing the raw identifier is shown: the explainer
tests prevent that from happening in production.
"""

from __future__ import annotations

from dataclasses import dataclass

from vela.core_dcc.state_machine import DownloadState
from vela.core_irc.connection_sm import ConnState
from vela.core_irc.explainer import Explanation, LearnTopic
from vela.i18n import fill, has, raw, tr


def resource_name(template_id: str) -> str:
    return template_id.replace(".", "_")


def _by_name(name: str) -> str | None:
    return raw(name) if has(name) else None


def explanation(e: Explanation) -> str:
    template = _by_name(resource_name(e.template_id))
    return e.template_id if template is None else fill(template, dict(e.args))


def field_label(label_id: str) -> str:
    return _by_name(resource_name(label_id)) or label_id


@dataclass(frozen=True, slots=True)
class ErrorText:
    what: str
    cause: str
    action: str
    code: str


def error(code: str) -> ErrorText:
    """Errore identificato dal codice stabile `AREA-NNN` (CONTRACTS §8)."""
    key = "err_" + code.lower().replace("-", "_")
    return ErrorText(_by_name(f"{key}_what") or code, _by_name(f"{key}_cause") or "",
                     _by_name(f"{key}_action") or "", code)


def download_state(state: DownloadState) -> str:
    return _by_name(f"dl_state_{state.name}") or state.name


def conn_state(state: ConnState) -> str:
    return _by_name(f"conn_state_{state.name}") or state.name


def learn(topic: LearnTopic, section: str) -> str:
    return _by_name(f"learn_{topic.name.lower()}_{section}") or ""


def verify_task(topic: LearnTopic) -> str:
    return _by_name(f"verify_task_{topic.name.lower()}") or topic.name


def origin_label(origin: str | None) -> str | None:
    match origin:
        case None:
            return None
        case "autojoin":
            return tr("origin_autojoin")
        case "perform":
            return tr("origin_perform")
        case "console":
            return tr("origin_console")
        case _:
            return origin
