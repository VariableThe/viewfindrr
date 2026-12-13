"""One opted-in phone, one TLS connection, no HTTP, discovery, or remote code.

The network worker never touches the camera or Qt. The desktop consumes the
bounded stream of Requests and validates permissions against the actual camera.
"""

from __future__ import annotations

import datetime as dt
import hmac
import ipaddress
import json
import os
import queue
import secrets
import socket
import ssl
import tempfile
import threading
import time
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

PAIR_SECONDS = 180
APPROVE_SECONDS = 45
IDLE_SECONDS = 90
MAX_REQUEST = 2048
MAX_RESPONSE = 65536
LAN = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
TAILNET = ipaddress.ip_network("100.64.0.0/10")
ACTIONS = ("zoom_in", "zoom_out", "focus")
SETTINGS = ("iso", "shutter", "aperture", "white_balance", "focus_mode")


def _network(host: str) -> str:
    ip = ipaddress.IPv4Address(host)
    if any(ip in block for block in LAN):
        return "lan"
    if ip in TAILNET:
        return "tailnet"
    if host == "127.0.0.1":
        return "loopback"  # Local protocol tests only; not offered in the UI.
    raise ValueError("Choose one private IPv4 address.")


def _tls_context() -> tuple[ssl.SSLContext, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "viewfindrr")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=24))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers("ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384")
    # Python's ssl API needs a filesystem path. Never persist a pairing key.
    with tempfile.TemporaryDirectory(prefix="viewfindrr-") as folder:
        path = os.path.join(folder, "pair.pem")
        with open(path, "xb") as pem:
            pem.write(cert.public_bytes(serialization.Encoding.PEM))
            pem.write(key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ))
        context.load_cert_chain(path)
    return context, cert.fingerprint(hashes.SHA256()).hex()


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("Duplicate key")
    return obj


def parse_frame(frame: bytes) -> dict[str, str]:
    """Strict, flat v1 commands; never forward arbitrary names to a backend."""
    if not 0 < len(frame) <= MAX_REQUEST:
        raise ValueError("Invalid frame size")
    msg = json.loads(frame.decode("utf-8"), object_pairs_hook=_unique)
    if type(msg) is not dict or any(type(v) is not str for v in msg.values()):
        raise ValueError("Expected a flat object")
    op = msg.get("op")
    if op in ("state", "ping") and len(msg) == 1:
        return msg
    if op == "pair" and msg.keys() == {"op", "pin"}:
        pin = msg["pin"]
        if len(pin) == 8 and pin.isascii() and pin.isdecimal():
            return msg
    if op == "action" and msg.keys() == {"op", "name"} and msg["name"] in ACTIONS:
        return msg
    if op == "set" and msg.keys() == {"op", "name", "value"} and msg["name"] in SETTINGS:
        if 0 < len(msg["value"]) <= 128 and msg["value"].isprintable():
            return msg
    raise ValueError("Invalid command")


def _receive(conn: ssl.SSLSocket, deadline: float) -> dict[str, str]:
    # One request at a time. No command pipelines or unbounded/slow lines.
    data = bytearray()
    while len(data) <= MAX_REQUEST:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        conn.settimeout(left)
        chunk = conn.recv(MAX_REQUEST + 1 - len(data))
        if not chunk:
            raise ConnectionError("Peer disconnected")
        data.extend(chunk)
        if b"\n" in chunk:
            if not data.endswith(b"\n") or data.count(b"\n") != 1:
                raise ValueError("Invalid framing")
            return parse_frame(bytes(data[:-1]))
    raise ValueError("Request too long")


def _send(conn: ssl.SSLSocket, result: dict[str, Any]) -> None:
    wire = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(wire) > MAX_RESPONSE:
        wire = b'{"ok":false,"error":"Camera reported too many options."}'
    conn.settimeout(4)
    conn.sendall(wire + b"\n")


class Request:
    def __init__(self, peer: str, data: dict[str, str], stop: threading.Event, deadline: float) -> None:
        self.kind = data["op"]
        self.peer = peer
        self.data = data
        self._stop = stop
        self._deadline = deadline
        self._ready = threading.Event()
        self._response: dict[str, Any] = {}

    @property
    def cancelled(self) -> bool:
        return self._stop.is_set() or time.monotonic() >= self._deadline

    def respond(self, response: dict[str, Any]) -> None:
        if not self.cancelled and not self._ready.is_set():
            self._response = response
            self._ready.set()

    def wait(self) -> dict[str, Any]:
        while not self.cancelled:
            if self._ready.wait(0.1) and not self.cancelled:
                return self._response
        raise TimeoutError


class RemoteServer:
    """Single-use LAN/Tailscale pairing invitation. Call close() to revoke."""

    def __init__(self, host: str) -> None:
        self._network = _network(host)
        self.host = host
        self.port = 0
        self.events: queue.Queue[Request] = queue.Queue()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._listener: socket.socket | None = None
        self._client: ssl.SSLSocket | None = None
        self.pin = f"{secrets.randbelow(100_000_000):08d}"
        self.fingerprint = ""
        self._expires = 0.0

    @property
    def qr(self) -> str:
        return f"vfr1:{self.host}:{self.port}:{self.fingerprint}:{self.pin}"

    def start(self) -> None:
        if self.port or self._stop.is_set():
            raise ValueError("Start a new pairing session.")
        context, self.fingerprint = _tls_context()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind((self.host, 0))
            listener.listen(2)
            listener.settimeout(0.3)
            self.port = listener.getsockname()[1]
            self._listener = listener
            self._expires = time.monotonic() + PAIR_SECONDS
            threading.Thread(
                target=self._serve, args=(listener, context), name="PhoneRemote", daemon=True
            ).start()
        except Exception:
            listener.close()
            raise

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            for stream in (self._listener, self._client):
                if stream is not None:
                    try:
                        stream.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    stream.close()

    def _ask(self, peer: str, data: dict[str, str], deadline: float) -> dict[str, Any]:
        req = Request(peer, data, self._stop, deadline)
        self.events.put(req)
        return req.wait()

    def _serve(self, listener: socket.socket, context: ssl.SSLContext) -> None:
        attempts = 0
        claimed = False
        try:
            while not self._stop.is_set() and time.monotonic() < self._expires and attempts < 5:
                try:
                    raw, (peer, _) = listener.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                try:
                    with raw:
                        if _network(peer) != self._network:
                            continue
                        with context.wrap_socket(raw, server_side=True, do_handshake_on_connect=False) as conn:
                            with self._lock:
                                if self._stop.is_set():
                                    return
                                self._client = conn
                            conn.settimeout(max(0.1, min(5, self._expires - time.monotonic())))
                            conn.do_handshake()
                            request = _receive(conn, min(self._expires, time.monotonic() + 5))
                            if request["op"] != "pair" or not hmac.compare_digest(request["pin"], self.pin):
                                attempts += 1
                                _send(conn, {"ok": False, "error": "Check your pairing code."})
                                continue
                            # A valid PIN consumes this invitation even on rejection/disconnect.
                            claimed = True
                            listener.close()
                            approval = self._ask(peer, {"op": "approve"}, min(
                                self._expires, time.monotonic() + APPROVE_SECONDS
                            ))
                            if approval.get("ok") is not True:
                                _send(conn, {"ok": False, "error": "Pairing declined."})
                                return
                            _send(conn, {"ok": True})
                            self._session(conn, peer)
                except (OSError, ValueError, RecursionError):
                    # Never log QR payloads, credential material or untrusted frames.
                    pass
                finally:
                    with self._lock:
                        self._client = None
                if claimed:
                    return
        finally:
            self.close()
            self.events.put(Request("", {"op": "end"}, self._stop, float("inf")))

    def _session(self, conn: ssl.SSLSocket, peer: str) -> None:
        last = 0.0
        while not self._stop.is_set():
            request = _receive(conn, time.monotonic() + IDLE_SECONDS)
            op = request["op"]
            if op == "pair":
                return
            # Rate-limit operations, including tiny ping packets, with no backlog.
            if self._stop.wait(max(0.0, last + 0.12 - time.monotonic())):
                return
            last = time.monotonic()
            if op == "ping":
                _send(conn, {"ok": True})
            else:
                _send(conn, self._ask(peer, request, last + 25))
