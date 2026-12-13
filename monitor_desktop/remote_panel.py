"""Optional, local phone remote controls for the Qt desktop.

The listener only transports validated requests. The dialog handles approvals and
UI updates on Qt; a single worker performs blocking camera I/O, never Qt calls.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from ipaddress import IPv4Address, IPv4Network
from queue import Empty
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtNetwork import QNetworkInterface
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from .backends import CameraError, FocusReleaseError, PHONE_SETTINGS

if TYPE_CHECKING:
    from .app import MonitorWindow
    from .remote_server import RemoteServer, Request


_LOCAL_NETWORKS = tuple(IPv4Network(network) for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"))
_TAILSCALE_RANGE = _LOCAL_NETWORKS[-1]
_PHONE_ACTIONS = frozenset(("zoom_in", "zoom_out", "focus"))
_MAX_CHOICES = 128
_MAX_VALUE_BYTES = 64


def local_ipv4(address: str) -> bool:
    try:
        ip = IPv4Address(address)
    except ValueError:
        return False
    return any(ip in network for network in _LOCAL_NETWORKS)


def network_addresses() -> list[tuple[str, str]]:
    flags = QNetworkInterface.InterfaceFlag
    links = {}
    for interface in QNetworkInterface.allInterfaces():
        if not interface.flags() & flags.IsUp or interface.flags() & flags.IsLoopBack:
            continue
        for entry in interface.addressEntries():
            address = entry.ip().toString()
            if not local_ipv4(address):
                continue
            link = interface.humanReadableName() or interface.name()
            scope = "Tailscale / private tunnel" if IPv4Address(address) in _TAILSCALE_RANGE else "Local network"
            links[address] = f"{scope} · {link} · {address}"
    return sorted(((label, address) for address, label in links.items()), key=lambda item: item[0])


def qr_pixmap(text: str) -> QPixmap:
    import qrcode

    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=4)
    code.add_data(text)
    code.make(fit=True)
    cells = code.get_matrix()
    scale = max(3, 270 // len(cells))
    image = QImage(len(cells) * scale, len(cells) * scale, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    try:
        for y, row in enumerate(cells):
            for x, dark in enumerate(row):
                if dark:
                    painter.fillRect(x * scale, y * scale, scale, scale, Qt.GlobalColor.black)
    finally:
        painter.end()
    return QPixmap.fromImage(image)


def _safe_choices(values: list[str]) -> list[str]:
    return list(dict.fromkeys(
        value for value in values
        if isinstance(value, str) and value and value.isprintable() and len(value.encode("utf-8")) <= _MAX_VALUE_BYTES
    ))[:_MAX_CHOICES]


class PhoneRemotePanel(QDialog):
    """Controls pairing and capability-aware dispatch; never auto-enables."""

    def __init__(self, window: MonitorWindow) -> None:
        super().__init__(window)
        self.window = window
        self.server: RemoteServer | None = None
        self._camera: tuple[Any, str] | None = None
        self._approval: Request | None = None
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="PhoneCamera")
        self._job: tuple[Request, Future] | None = None
        self._peer_approved = False
        self.setWindowTitle("Viewfindrr · Phone remote")
        self.setMinimumWidth(530)

        layout = QVBoxLayout(self)
        heading = QLabel("PHONE REMOTE")
        heading.setStyleSheet("font-size: 16px; font-weight: bold; color: #f4f7f2;")
        layout.addWidget(heading)

        details = QLabel("Give one Android phone control of the connected camera. Use the same Wi-Fi or an existing private Tailscale connection. No video is shared.")
        details.setWordWrap(True)
        layout.addWidget(details)
        selector = QHBoxLayout()
        self.addresses = QComboBox()
        self.addresses.currentIndexChanged.connect(self._update_buttons)
        selector.addWidget(self.addresses, 1)
        self.refresh = QPushButton("Refresh")
        self.refresh.clicked.connect(self.refresh_networks)
        selector.addWidget(self.refresh)
        layout.addLayout(selector)

        self.status = QLabel("Phone remote is off.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.qr.setAccessibleName("Scan this pairing code from Viewfindrr for Android")
        layout.addWidget(self.qr)
        self.qr.hide()
        self.manual = QLabel()
        self.manual.setTextFormat(Qt.TextFormat.PlainText)
        self.manual.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.manual.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.manual)
        self.manual.hide()

        approval = QHBoxLayout()
        self.allow = QPushButton("Approve this phone")
        self.allow.clicked.connect(lambda: self._decide(True))
        approval.addWidget(self.allow)
        self.deny = QPushButton("Reject")
        self.deny.clicked.connect(lambda: self._decide(False))
        approval.addWidget(self.deny)
        layout.addLayout(approval)
        self.allow.hide()
        self.deny.hide()

        buttons = QHBoxLayout()
        self.enable = QPushButton("Start pairing")
        self.enable.clicked.connect(self._start)
        buttons.addWidget(self.enable)
        self.revoke = QPushButton("Turn off / revoke")
        self.revoke.clicked.connect(lambda: self.stop("Phone remote turned off."))
        buttons.addWidget(self.revoke)
        dismiss = QPushButton("Hide")
        dismiss.clicked.connect(self.hide)
        buttons.addWidget(dismiss)
        layout.addLayout(buttons)

        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self._poll)
        self.refresh_networks()

    def _update_buttons(self) -> None:
        # The selector can emit during construction.
        if not hasattr(self, "enable"):
            return
        active = self.server is not None
        self.enable.setEnabled(not active and not self.busy and self.addresses.currentData() is not None and self.window.phone_camera() is not None)
        self.revoke.setEnabled(active)
        self.addresses.setEnabled(not active)
        self.refresh.setEnabled(not active)

    def present(self) -> None:
        if self.server is None:
            self.refresh_camera()
            self.refresh_networks()
        self.show()
        self.raise_()
        self.activateWindow()

    def refresh_camera(self) -> None:
        if self.server is not None:
            return
        self._update_buttons()
        camera = self.window.phone_camera()
        if camera is not None:
            self.status.setText(f"Phone remote is off · {camera[1]}")
        else:
            self.status.setText("Connect a supported Sony camera in Viewfindrr first. The phone cannot control a video-only source or the SDK server backend.")

    def refresh_networks(self) -> None:
        selected = self.addresses.currentData()
        self.addresses.clear()
        self.addresses.addItem("Choose a private IPv4 interface", None)
        for label, address in network_addresses():
            self.addresses.addItem(label, address)
        if self.addresses.count() == 1:
            self.addresses.setItemText(0, "No private IPv4 interface is available")
        previous = self.addresses.findData(selected) if selected is not None else -1
        self.addresses.setCurrentIndex(max(0, previous))
        self._update_buttons()

    @property
    def busy(self) -> bool:
        return self._job is not None

    def _start(self) -> None:
        if self.server is not None or self.busy:
            return
        camera = self.window.phone_camera()
        address = self.addresses.currentData()
        if camera is None or not isinstance(address, str) or not local_ipv4(address):
            return

        server = None
        try:
            from .remote_server import RemoteServer

            server = RemoteServer(address)
            server.start()
            picture = qr_pixmap(server.qr)
        except (ImportError, OSError, ValueError):
            if server is not None:
                server.close()
            self.status.setText("Could not start pairing on this interface. Check your app installation and network, then try again.")
            return
        self.server, self._camera = server, camera
        self.qr.setPixmap(picture)
        self.qr.show()
        self.manual.setText(
            f"Manual entry\n{address}:{server.port}\nFingerprint  {server.fingerprint[:16]}\nPairing PIN   {server.pin}"
        )
        self.manual.show()
        self.status.setText("Scan the code in the Android app or enter the values below. Pairing expires in 3 minutes. Approve the phone here after it connects.")
        self.window.set_phone_remote_status("Pairing")
        self._update_buttons()
        self.timer.start()

    def stop(self, message: str) -> None:
        # A running hardware pulse must finish its local release even on revoke.
        if not self.busy:
            self.timer.stop()
        server, self.server = self.server, None
        self._camera = None
        self._peer_approved = False
        self._approval = None
        self.allow.hide()
        self.deny.hide()
        self.qr.clear()
        self.qr.hide()
        self.manual.clear()
        self.manual.hide()
        if server is not None:
            server.close()
        self.status.setText(message)
        self.window.set_phone_remote_status("")
        self._update_buttons()

    def _decide(self, approved: bool) -> None:
        request, self._approval = self._approval, None
        self.allow.hide()
        self.deny.hide()
        if request is None or request.cancelled or self.server is None:
            return
        if approved:
            if not self._same_camera():
                self.stop("Pairing ended because the camera changed.")
                return
            self._peer_approved = True
            self.qr.clear()
            self.qr.hide()
            self.manual.clear()
            self.manual.hide()
            self.status.setText(f"Phone approved · {request.peer}. Turn off to revoke its access.")
            self.window.set_phone_remote_status("Connected")
        else:
            self.status.setText("Pairing request rejected.")
        request.respond({"ok": approved})

    def _same_camera(self) -> bool:
        current = self.window.phone_camera()
        return self._camera is not None and current is not None and self._camera[0] is current[0]

    def _poll(self) -> None:
        if self._job is not None:
            request, job = self._job
            if not job.done():
                return
            self._job = None
            self.window._pending_camera_commands -= 1
            self._finish(request, job)
        if self.server is None:
            self.timer.stop()
            self._update_buttons()
            return
        try:
            request = self.server.events.get_nowait()
        except Empty:
            return
        if request.kind == "end":
            self.stop("Phone remote ended. Start pairing again to reconnect.")
            return
        if request.cancelled:
            return
        if not self._same_camera():
            self.stop("Phone remote ended because the camera changed.")
            return
        if request.kind == "approve":
            if self._approval or self._peer_approved:
                request.respond({"ok": False})
                return
            self._approval = request
            self.status.setText(f"Approve the phone at {request.peer}? Only approve if you just scanned or entered the pairing details yourself.")
            self.allow.show()
            self.deny.show()
            self.show()
            self.raise_()
            self.activateWindow()
            return
        if not self._peer_approved:
            request.respond({"ok": False, "error": "Approve the phone on the desktop first."})
            return
        self._job = request, self._worker.submit(self._operate, self._camera, request)
        self.window._pending_camera_commands += 1

    def _finish(self, request: Request, job: Future) -> None:
        # Called only from Qt's timer, never the worker.
        try:
            result = job.result()
        except FocusReleaseError:
            reason = "Phone remote stopped: autofocus release was not confirmed. Check the camera."
            self.stop(reason)
            self.window._notify(reason, error=True)
            return
        except CameraError:
            result = {"ok": False, "error": "Camera did not confirm the command."}
        except Exception:
            self.stop("Unexpected camera error. Check the camera and start a new pairing.")
            return
        if request.cancelled or self.server is None or not self._same_camera():
            return
        if result["ok"] and request.kind != "state":
            self.window._record_activity()
            if request.kind == "set":
                self.window.phone_setting_applied(request.data["name"], request.data["value"])
        request.respond(result)

    @staticmethod
    def _operate(camera: tuple[Any, str], request: Request) -> dict:
        # A fresh eligibility check is required even if the phone just refreshed.
        backend, camera_name = camera
        if request.cancelled:
            return {"ok": False}
        if request.kind == "state":
            settings, current = {}, {}
            for name in PHONE_SETTINGS:
                if request.cancelled:
                    return {"ok": False}
                try:
                    values, actual = backend.phone_setting(name)
                except CameraError:
                    continue
                choices = _safe_choices(values)
                if choices:
                    settings[name] = choices
                    if actual in choices:
                        current[name] = actual
            return {
                "ok": True,
                "camera": camera_name,
                "actions": [action for action in backend.phone_actions() if action in _PHONE_ACTIONS],
                "settings": settings,
                "current": current,
            }

        name = request.data.get("name")
        if request.kind == "action" and isinstance(name, str) and name in _PHONE_ACTIONS:
            backend.phone_action(name)
        elif request.kind == "set" and name in PHONE_SETTINGS:
            value = request.data.get("value")
            choices = _safe_choices(backend.phone_setting(name)[0])
            if request.cancelled or not isinstance(value, str) or value not in choices:
                return {"ok": False, "error": "Value no longer offered by the camera."}
            backend.phone_set(name, value)
        else:
            return {"ok": False, "error": "Unsupported camera control."}
        return {"ok": True}
