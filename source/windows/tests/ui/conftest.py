"""UI fixtures: real services in a temporary folder, in-memory secrets, network loop started.

No network: no server configured, so no connection starts.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from vela.i18n import set_language
from vela.services.app_services import AppServices
from vela.ui.context import UiContext
from vela.ui.runtime import AsyncRuntime


class MemorySecrets:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def set(self, key: str, value: str) -> None:
        self.values[key] = value

    def delete(self, key: str) -> None:
        self.values.pop(key, None)


@pytest.fixture
def ctx(tmp_path: Path, qapp: object) -> Iterator[UiContext]:
    set_language("it")
    runtime = AsyncRuntime()
    runtime.start()
    services = runtime.submit(_make(tmp_path)).result(10)
    context = UiContext(services, runtime)
    yield context
    context.bridge.detach(runtime)
    runtime.submit(services.stop()).result(10)
    runtime.stop()


async def _make(base: Path) -> AppServices:
    s = AppServices(base / "data", MemorySecrets())
    await s.start()
    return s
