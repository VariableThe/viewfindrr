"""Exercise Android's Java network/scanner classes and desktop Qt controls together.

Uses loopback exclusively. The Sony JSON-RPC endpoint and approval click are
simulated; TLS, invitation creation/decoding and all app dispatch paths are real.
"""

import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from monitor_desktop.app import MonitorWindow
from monitor_desktop.backends import CameraDevice, SonyRemoteApiBackend


def run(mode: str, app: QApplication, window: MonitorWindow) -> None:
    commands = []
    iso = "100"

    def camera(method, args, **kw):
        nonlocal iso
        if method == "getAvailableIsoSpeedRate":
            return {"result": [iso, ["100", "400"]]}
        if method == "setIsoSpeedRate":
            iso = args[0]
        commands.append((method, args))
        return {}

    backend = SonyRemoteApiBackend("127.0.0.1")
    backend.available_api_names = {
        "actZoom", "actHalfPressShutter", "cancelHalfPressShutter",
        "getAvailableIsoSpeedRate", "setIsoSpeedRate",
    }
    backend._call = camera
    window._complete_camera_connection(backend, CameraDevice("fixture", "Sony test", "Wi-Fi"))
    commands.clear()
    with patch("monitor_desktop.remote_panel.network_addresses", return_value=[("Test", "127.0.0.1")]):
        window.phone_remote_button.click()
    panel = window._phone_remote
    panel.addresses.setCurrentIndex(1)
    with patch("monitor_desktop.remote_panel.local_ipv4", return_value=True):
        panel.enable.click()
    assert panel.server, panel.status.text()
    image = panel.qr.pixmap().toImage().convertToFormat(QImage.Format.Format_Grayscale8)
    edge = image.width()
    data = struct.pack(">I", edge) + b"".join(bytes(image.constScanLine(i)[:edge]) for i in range(edge))
    with subprocess.Popen(["java", "-cp", sys.argv[1], "win.vrbl.viewfindrr.Loopback", mode],
                          stdin=subprocess.PIPE) as proc:
        try:
            proc.stdin.write(data)
            proc.stdin.close()
            deadline = time.monotonic() + 18
            approved = False
            while time.monotonic() < deadline:
                app.processEvents()
                if panel.allow.isVisible():
                    assert not approved and not commands
                    approved = True
                    panel.allow.click()
                if proc.poll() is not None and panel.server is None:
                    break
                time.sleep(0.01)
            assert proc.poll() == 0 and approved and panel.server is None, panel.status.text()
        finally:
            if proc.poll() is None:
                proc.kill()
    assert commands == [
        ("actZoom", ["in", "1shot"]), ("actZoom", ["out", "1shot"]),
        ("actHalfPressShutter", []), ("cancelHalfPressShutter", []),
        ("setIsoSpeedRate", ["400"]),
    ], commands
    print(f"PASS: {mode}, QR decoding, TLS pin rejection, approval, zoom, AF, ISO, disconnect")


if __name__ == "__main__":
    application = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        main = MonitorWindow(*(Path(tmp) / f"{name}.json" for name in ("presets", "vcam", "idle")))
        try:
            for kind in ("qr", "manual"):
                run(kind, application, main)
        finally:
            main.close()
