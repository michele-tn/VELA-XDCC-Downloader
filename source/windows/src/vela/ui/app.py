"""Windows app startup: QApplication, network loop, services, window and orderly shutdown."""

from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from vela import brand
from vela.data.database import DatabaseError
from vela.data.secret_store import SecretStoreError
from vela.i18n import set_language
from vela.services import app_logging
from vela.services.app_services import AppServices, data_dir
from vela.ui import icons
from vela.ui.context import UiContext
from vela.ui.main_window import MainWindow, apply_theme
from vela.ui.runtime import AsyncRuntime

log = logging.getLogger(__name__)
SHUTDOWN_TIMEOUT_S = 10.0


async def _create_services() -> AppServices:
    services = AppServices()
    await services.start()
    return services


def main(argv: list[str] | None = None) -> int:
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(brand.NAME)
    app.setApplicationDisplayName(brand.FULL_NAME)
    app.setOrganizationName(brand.NAME)
    app.setWindowIcon(icons.app_icon())
    app.setQuitOnLastWindowClosed(False)  # closing always goes through MainWindow.closeEvent

    # Temporary logging without known secrets until the profiles are read; then the full masker is used.
    app_logging.configure(data_dir() / "logs", lambda line: line)
    runtime = AsyncRuntime()
    runtime.start()
    try:
        services = runtime.submit(_create_services()).result(30)
    except (DatabaseError, SecretStoreError, OSError) as e:
        log.error("startup failed", exc_info=e)
        QMessageBox.critical(None, brand.FULL_NAME, f"{type(e).__name__}: {e}")
        runtime.stop()
        return 1
    app_logging.configure(services.log_dir, services.mask)
    set_language(services.settings.language.tag or "SYSTEM")
    ctx = UiContext(services, runtime)
    apply_theme(ctx)

    def shutdown() -> None:
        ctx.bridge.detach(runtime)
        try:
            runtime.submit(services.stop()).result(SHUTDOWN_TIMEOUT_S)
        except TimeoutError:
            log.warning("services shutdown exceeded %.0f s", SHUTDOWN_TIMEOUT_S)
        runtime.stop()
        app.quit()

    window = MainWindow(ctx, shutdown)
    window.show()
    log.info("%s started (data in %s)", brand.version_reply(), services.base_dir)
    return app.exec()
