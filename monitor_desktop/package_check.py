"""Exercise a packaged desktop installation without opening camera hardware."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


def check_install() -> int:
    # The application has not created its QApplication yet. Do not contact
    # a display server, start USB discovery or bind a socket during this test.
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

    import cv2
    import gphoto2
    import numpy as np
    import pyvirtualcam
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from . import __version__
    from .app import MonitorWindow, load_application_fonts, window_icon
    from .remote_panel import qr_pixmap
    from .remote_server import _tls_context

    drivers = gphoto2.CameraAbilitiesList()
    drivers.load()
    if drivers.count() < 1 or not pyvirtualcam.Camera:
        raise RuntimeError("Camera bindings are unavailable.")
    if not cv2.imencode(".png", np.zeros((24, 32, 3), dtype=np.uint8))[0]:
        raise RuntimeError("OpenCV image encoding failed.")
    _tls_context()  # Ephemeral credentials; no server or connection.

    app = QApplication([sys.argv[0]])
    app.setApplicationName("viewfindrr-smoke")
    app.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory() as tmp:
        window = MonitorWindow(*(Path(tmp) / f"{name}.json" for name in ("presets", "vcam", "idle")))
        window._auto_connect_scheduled = True
        window.show()
        window.show_settings()
        if os.getenv("VIEWFINDRR_PACKAGE_MANAGER") == "homebrew" and window.settings_dialog.update_button.isEnabled():
            raise RuntimeError("Homebrew installs must not launch the source updater.")
        window.show_phone_remote()
        if window_icon().isNull() or not load_application_fonts() or qr_pixmap("fixture").isNull():
            raise RuntimeError("Missing application resources.")
        QTimer.singleShot(200, app.quit)
        status = app.exec()
        window.close()
    if not status:
        print(f"viewfindrr {__version__} smoke passed")
    return status
