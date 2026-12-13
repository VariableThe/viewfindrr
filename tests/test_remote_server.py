"""Low-level fail-closed checks for the Android TLS listener (loopback only)."""

import hashlib
import json
import socket
import ssl
import unittest
from unittest.mock import patch

from monitor_desktop.remote_server import RemoteServer, parse_frame


class ProtocolTests(unittest.TestCase):
    def test_allowlist_and_strict_framing(self):
        self.assertEqual(parse_frame(b'{"op":"action","name":"focus"}')["name"], "focus")
        for raw in (
            b'{"op":"record_start"}', b'{"op":"action","name":"zoom_stop"}',
            b'{"op":"action","name":"photo"}', b'{"op":"state","extra":""}',
            b'{"op":"state","op":"ping"}', b'{"op":"set","name":"iso","value":400}',
            b'{"op":"set","name":"iso","value":"x\\n"}',
            b'{"op":"set","name":"file","value":"x"}', b'{"op":"pair","pin":"1234"}',
            b'{"op":"ping","nested":{"value":1}}', b'[]', b'null', b'\xff', b" " * 2049,
        ):
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError):
                parse_frame(raw)

    def test_private_addresses_only(self):
        for host in ("0.0.0.0", "8.8.8.8", "100.63.0.1", "100.128.0.1", "hostname", "::"):
            with self.assertRaises(ValueError):
                RemoteServer(host)
        for host in ("192.168.1.1", "172.31.3.2", "10.0.0.1", "100.64.2.1", "100.127.3.5"):
            RemoteServer(host).close()


class ListenerTests(unittest.TestCase):
    def start(self):
        self.server = RemoteServer("127.0.0.1")
        self.server.start()
        self.addCleanup(self.server.close)

    def channel(self):
        # Test observes a self-signed cert and verifies its SHA-256 pin manually.
        raw = socket.create_connection((self.server.host, self.server.port), timeout=4)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        conn = context.wrap_socket(raw, server_hostname="localhost")
        self.addCleanup(conn.close)
        der = conn.getpeercert(binary_form=True)
        self.assertEqual(hashlib.sha256(der).hexdigest(), self.server.fingerprint)
        return conn

    def event(self, kind):
        request = self.server.events.get(timeout=3)
        self.assertEqual(kind, request.kind)
        return request

    def pair(self, conn):
        conn.sendall(json.dumps({"op": "pair", "pin": self.server.pin}).encode() + b"\n")
        return self.event("approve")

    def test_single_use_tls_and_revocation(self):
        self.start()
        conn = self.channel()
        with conn.makefile("rb") as reads:
            self.pair(conn).respond({"ok": True})
            self.assertTrue(json.loads(reads.readline())["ok"])
            with self.assertRaises(OSError):
                socket.create_connection((self.server.host, self.server.port), timeout=1)
            conn.sendall(b'{"op":"ping"}\n')
            self.assertTrue(json.loads(reads.readline())["ok"])
            conn.sendall(b'{"op":"state"}\n')
            state = self.event("state")
            self.server.close()
            self.assertTrue(state.cancelled)
            self.event("end")
            self.assertEqual(reads.readline(), b"")
        with self.assertRaises(ValueError):
            self.server.start()

    def test_no_access_before_pairing_or_after_denial(self):
        self.start()
        self.channel().sendall(b'{"op":"action","name":"focus"}\n')
        conn = self.channel()
        self.pair(conn).respond({"ok": False})
        self.assertFalse(json.loads(conn.recv(1024))["ok"])
        self.event("end")

    def test_wrong_pin_lockout(self):
        self.start()
        wrong = "00000000" if self.server.pin != "00000000" else "11111111"
        for _ in range(5):
            with self.channel() as conn:
                conn.sendall(json.dumps({"op": "pair", "pin": wrong}).encode() + b"\n")
                self.assertFalse(json.loads(conn.recv(1024))["ok"])
        self.event("end")

    def test_expired_invitation(self):
        with patch("monitor_desktop.remote_server.PAIR_SECONDS", 0.01):
            self.start()
            self.event("end")

    def test_expired_approval_cannot_allow_late_request(self):
        with patch("monitor_desktop.remote_server.APPROVE_SECONDS", 0.15):
            self.start()
            conn = self.channel()
            pending = self.pair(conn)
            self.event("end")
            self.assertTrue(pending.cancelled)
            pending.respond({"ok": True})
            self.assertEqual(conn.recv(1024), b"")

    def test_invalid_frame_ends_paired_session(self):
        self.start()
        conn = self.channel()
        self.pair(conn).respond({"ok": True})
        self.assertTrue(json.loads(conn.recv(1024))["ok"])
        conn.sendall(b'{"op":"action","name":"record_start"}\n')
        self.event("end")
