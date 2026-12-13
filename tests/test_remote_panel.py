from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from monitor_desktop.app import MonitorWindow
from monitor_desktop.backends import CameraDevice, CameraError, FocusReleaseError, GPhotoBackend, SonyRemoteApiBackend
from monitor_desktop.remote_panel import local_ipv4


class DummyServer:
    port = 10423
    fingerprint = "f0" * 32
    pin = "00000000"
    qr = "Offline test QR; not a pairing invitation"

    def __init__(self, address: str) -> None:
        self.address = address
        self.events = Queue()
        self.closed = False

    def start(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class Request:
    peer = "192.168.77.31"

    def __init__(self, kind: str, *, cancelled: bool = False, **data: str) -> None:
        self.kind, self.data, self.cancelled = kind, data, cancelled
        self.response = None

    def respond(self, message: dict) -> None:
        self.response = message


class PhonePairingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window = MonitorWindow(*(Path(folder.name) / f"{name}.json" for name in ("presets", "vcam", "idle")))
        self.addCleanup(self.window.close)
        self.addCleanup(self.window.deleteLater)
        self.backend = SonyRemoteApiBackend("192.168.77.22")
        self.backend._call = Mock(return_value={})
        self.backend.available_api_names = {"actZoom", "getAvailableIsoSpeedRate", "setIsoSpeedRate"}
        self.backend._call.side_effect = self.camera_call
        self.window._complete_camera_connection(
            self.backend, CameraDevice("mock", "Sony demo camera", "Sony Wi-Fi Remote API")
        )
        self.backend._call.reset_mock()

    @staticmethod
    def camera_call(method, _params, **_kwargs):
        if method == "getAvailableIsoSpeedRate":
            return {"result": ["200", ["100", "200", "400"]]}
        return {}

    def start_pairing(self) -> DummyServer:
        with patch("monitor_desktop.remote_panel.network_addresses", return_value=[("Local test network", "192.168.77.10")]):
            self.window.phone_remote_button.click()
        self.panel = self.window._phone_remote
        self.assertIsNone(self.panel.server)
        self.panel.addresses.setCurrentIndex(0)
        self.assertFalse(self.panel.enable.isEnabled())
        self.panel.addresses.setCurrentIndex(1)
        self.assertTrue(self.panel.enable.isEnabled())
        with patch.dict("sys.modules", {"monitor_desktop.remote_server": SimpleNamespace(RemoteServer=DummyServer)}):
            self.panel.enable.click()
        self.assertEqual(self.window.phone_remote_button.text(), "Phone: Pairing")
        self.assertFalse(self.panel.qr.pixmap().isNull())
        self.assertIn("192.168.77.10:10423", self.panel.manual.text())
        return self.panel.server

    def request(self, kind: str, **data) -> Request:
        request = Request(kind, **data)
        self.panel.server.events.put_nowait(request)
        self.panel._poll()
        deadline = time.monotonic() + 2
        while self.panel.busy and time.monotonic() < deadline:
            time.sleep(0.005)
            self.panel._poll()
        self.assertFalse(self.panel.busy)
        return request

    def pair(self) -> None:
        request = self.request("approve")
        self.assertIsNone(request.response)
        self.panel.allow.click()
        self.assertEqual(request.response, {"ok": True})
        self.assertEqual(self.window.phone_remote_button.text(), "Phone: Connected")
        self.assertEqual(self.panel.manual.text(), "")
        self.assertTrue(self.panel.qr.pixmap().isNull())

    def test_controls_require_approval_and_validate_advertised_options(self) -> None:
        self.start_pairing()
        self.assertIsNone(self.request("action", name="zoom_out", cancelled=True).response)
        self.assertFalse(self.request("action", name="zoom_out").response["ok"])
        self.backend._call.assert_not_called()

        self.pair()
        state = self.request("state").response
        self.assertEqual(state["camera"], "Sony demo camera")
        self.assertEqual(set(state["actions"]), {"zoom_in", "zoom_out"})
        self.assertEqual(state["settings"], {"iso": ["100", "200", "400"]})
        self.assertEqual(state["current"], {"iso": "200"})
        self.assertFalse(self.request("set", name="iso", value="800").response["ok"])
        self.assertFalse(self.request("action", name="record_start").response["ok"])
        self.assertFalse(self.request("action", name="focus").response["ok"])

        self.assertEqual(self.request("set", name="iso", value="400").response, {"ok": True})
        self.assertEqual(self.window.camera_setting_boxes["iso"].currentText(), "400")
        self.backend._call.assert_called_with("setIsoSpeedRate", ["400"], timeout=2.0)
        self.assertEqual(self.request("action", name="zoom_out").response, {"ok": True})
        self.backend._call.assert_called_with("actZoom", ["out", "1shot"], timeout=2.0)

    def test_revoke_clears_pairing_and_prevents_pending_commands(self) -> None:
        server = self.start_pairing()
        self.pair()
        server.events.put_nowait(Request("action", name="zoom_in"))
        self.panel.revoke.click()
        self.panel._poll()
        self.backend._call.assert_not_called()
        self.assertTrue(server.closed)
        self.assertIsNone(self.panel.server)
        self.assertEqual(self.window.phone_remote_button.text(), "Phone remote")

    def test_end_and_camera_lifecycle_revoke_access(self) -> None:
        server = self.start_pairing()
        self.request("end")
        self.assertTrue(server.closed)
        server = self.start_pairing()
        self.window.disconnect_source()
        self.assertTrue(server.closed)
        server = self.start_pairing()
        self.window.close()
        self.assertTrue(server.closed)

    def test_reject_does_not_grant_camera_access(self) -> None:
        self.start_pairing()
        request = self.request("approve")
        self.panel.deny.click()
        self.assertEqual(request.response, {"ok": False})
        self.assertFalse(self.request("action", name="zoom_in").response["ok"])
        self.backend._call.assert_not_called()

    def test_revoke_during_slow_setting_probe_prevents_the_write(self) -> None:
        server = self.start_pairing()
        self.pair()
        started, resume = threading.Event(), threading.Event()

        def probe(name):
            started.set()
            resume.wait(2)
            return ["100", "200"], "100"

        self.backend.phone_setting = probe
        self.backend.phone_set = Mock()
        request = Request("set", name="iso", value="200")
        server.events.put(request)
        self.panel._poll()
        self.assertTrue(started.wait(1))
        self.assertTrue(self.panel.busy)
        self.panel.revoke.click()
        self.assertTrue(server.closed)
        request.cancelled = True  # Real requests observe RemoteServer.close().
        resume.set()
        deadline = time.monotonic() + 2
        while self.panel.busy and time.monotonic() < deadline:
            time.sleep(0.005)
            self.panel._poll()
        self.assertFalse(self.panel.busy)
        self.assertEqual(self.window._pending_camera_commands, 0)
        self.backend.phone_set.assert_not_called()
        self.assertIsNone(request.response)

    def test_unconnected_cannot_start_server(self) -> None:
        self.window.active_backend = None
        with patch("monitor_desktop.remote_panel.network_addresses", return_value=[("Local test network", "192.168.77.10")]):
            self.window.phone_remote_button.click()
        panel = self.window._phone_remote
        panel.addresses.setCurrentIndex(1)
        self.assertFalse(panel.enable.isEnabled())
        self.assertIsNone(panel.server)


class PhoneBackendTests(unittest.TestCase):
    def test_network_binding_does_not_accept_public_loopback_or_wildcard_addresses(self) -> None:
        for address in ("10.0.1.2", "172.16.0.2", "192.168.0.2", "100.64.1.2", "100.127.0.1"):
            with self.subTest(address=address):
                self.assertTrue(local_ipv4(address))
        for address in ("0.0.0.0", "127.0.0.1", "8.8.8.8", "169.254.0.1", "100.128.0.1", "::1", "my.workstation"):
            with self.subTest(address=address):
                self.assertFalse(local_ipv4(address))

    def test_sony_autofocus_always_attempts_release_after_failed_half_press(self) -> None:
        backend = SonyRemoteApiBackend("192.168.77.22")
        backend.available_api_names = {"actHalfPressShutter", "cancelHalfPressShutter"}
        backend._call = Mock(side_effect=[CameraError("Timed out"), {}])
        with self.assertRaisesRegex(CameraError, "Timed out"):
            backend.phone_action("focus")
        self.assertEqual([call.args[0] for call in backend._call.call_args_list], ["actHalfPressShutter", "cancelHalfPressShutter"])

    def test_sony_autofocus_does_not_claim_success_after_failed_release(self) -> None:
        backend = SonyRemoteApiBackend("192.168.77.22")
        backend.available_api_names = {"actHalfPressShutter", "cancelHalfPressShutter"}
        backend._call = Mock(side_effect=[{}, CameraError("Timed out"), CameraError("Timed out")])
        with self.assertRaises(FocusReleaseError):
            backend.phone_action("focus")

    def test_gphoto_read_only_and_invalid_zoom_not_exposed(self) -> None:
        backend = GPhotoBackend()
        zoom_widget = Mock()
        zoom_widget.get_readonly.return_value = False
        zoom_widget.get_range.return_value = (0, 100, 1)
        zoom_widget.get_value.return_value = 42
        focus_widget = Mock()
        focus_widget.get_readonly.return_value = True
        backend._get_widget = Mock(side_effect={"zoom": zoom_widget, "autofocus": focus_widget}.__getitem__)
        self.assertEqual(backend.phone_actions(), ["zoom_out", "zoom_in"])
        zoom_widget.get_range.return_value = (0, float("inf"), 1)
        self.assertEqual(backend.phone_actions(), [])

    def test_sony_does_not_report_getter_only_or_unsupported_settings(self) -> None:
        backend = SonyRemoteApiBackend("192.168.77.22")
        backend.available_api_names = {"getAvailableIsoSpeedRate", "getAvailableWhiteBalance", "setWhiteBalance"}
        backend._call = Mock()
        self.assertEqual(backend.phone_setting("iso"), ([], None))
        self.assertEqual(backend.phone_setting("white_balance"), ([], None))
        backend._call.assert_not_called()
