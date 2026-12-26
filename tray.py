"""Tray icon for the windowless build: serves the app until Quit."""
import threading
import webbrowser
from pathlib import Path

import uvicorn
from PySide6 import QtCore, QtGui, QtWidgets

ICON_DIR = Path(__file__).parent / "static" / "icons"
# Styling the items drops Qt's empty icon column on the left.
MENU_STYLE = """
QMenu { background: palette(window); border: 1px solid palette(mid); padding: 4px; }
QMenu::item { color: palette(window-text); padding: 5px 28px 5px 12px; }
QMenu::item:selected { background: palette(highlight); color: palette(highlighted-text); }
"""


def run(app, host: str = "127.0.0.1", port: int = 8000) -> None:
    # log_config=None sends uvicorn's logs to the rotating logs.txt
    server = uvicorn.Server(uvicorn.Config(
        app, host=host, port=port, log_config=None, access_log=False,
        timeout_graceful_shutdown=5,
    ))
    thread = threading.Thread(target=server.run)

    qt = QtWidgets.QApplication([])
    qt.setQuitOnLastWindowClosed(False)

    icon = QtGui.QIcon()
    for size in (16, 32, 48, 128):
        icon.addFile(str(ICON_DIR / f"icon{size}.png"))

    def open_app():
        webbrowser.open(f"http://{host}:{port}")

    menu = QtWidgets.QMenu()
    menu.setStyleSheet(MENU_STYLE)
    menu.addAction("Open", open_app)
    menu.addAction("Quit", qt.quit)

    tray = QtWidgets.QSystemTrayIcon(icon)
    tray.setToolTip("localAssist")
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: reason == QtWidgets.QSystemTrayIcon.ActivationReason.Trigger and open_app()
    )

    # The server thread exits on its own if it can't start, e.g. port in use
    watchdog = QtCore.QTimer()
    watchdog.timeout.connect(lambda: thread.is_alive() or qt.quit())

    thread.start()
    tray.show()
    watchdog.start(1000)
    qt.exec()

    tray.hide()
    server.should_exit = True
    thread.join()
