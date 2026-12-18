"""Synthetic LAN policy and actual single-use TLS sessions for remote CI."""
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Interface
import json
import socket
import struct
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

from desktop import transfer_transport as lan


LOCAL = "192.168.10.130"
NETWORK = IPv4Interface(LOCAL + "/25")
LOOPBACK = "127.0.0.1"


def invitation(address="192.168.10.129", port="54321", direction="send"):
    return ":".join(("FOLDMAIL1", address, port, direction, "a" * 64, "b" * 64))


class NetworkPolicyTests(unittest.TestCase):
    def test_only_direct_private_unicast_addresses_are_offered(self):
        addresses = [
            "10.0.0.1/8", "172.16.0.2/12", str(NETWORK), str(NETWORK),
            "192.168.10.128/25", "192.168.10.255/25", "10.10.10.10/32",
            "127.0.0.1/8", "169.254.3.4/16", "100.64.1.2/10", "172.32.0.1/16",
            "192.0.2.1/24", "0.0.0.0/0", "239.1.1.1/8", "8.8.8.8/24",
            "10.0.0.1/4", "::1/128", "invalid",
        ]
        with patch.object(lan, "_desktop_networks", return_value=[(item, 5) for item in addresses]):
            self.assertCountEqual(lan.interfaces(), ["10.0.0.1", "172.16.0.2", LOCAL])

    def test_android_never_hosts_or_loads_the_server_key(self):
        device = Mock()
        device.transferNetworks.return_value = json.dumps([str(NETWORK)])
        with patch.dict(sys.modules, {"cryptography": None}), patch.object(socket, "socket") as dial:
            self.assertEqual(lan.interfaces(device), [])
            with self.assertRaises(OSError):
                lan.Transport(device).host(LOCAL, "send")
            dial.assert_not_called()

    def test_wrong_invitation_is_rejected_before_any_socket_or_dns_lookup(self):
        device = Mock()
        device.transferNetworks.return_value = json.dumps([str(NETWORK)])
        invalid = [None, {}, "https://example.com", invitation() + "\n", "X" * 5000,
                   invitation() + "|extra", invitation().replace("FOLDMAIL1", "FOLDMAIL2"),
                   invitation()[:-1], invitation()[:-1] + "z", invitation(direction="receive")]
        invalid += [invitation(port=port) for port in ("0", "443", "65536", "054321", "₁", "-1")]
        invalid += [invitation(address) for address in (
            LOCAL, "192.168.10.128", "192.168.10.255", "192.168.10.127", "192.168.11.5",
            "192.168.010.129", "0.0.0.0", "127.0.0.1", "localhost", "192.168.10.129.",
            "8.8.8.8", "224.0.0.1", "169.254.0.1", "255.255.255.255", "::ffff:192.168.10.129")]
        with patch.object(socket, "socket") as dial, patch.object(socket, "getaddrinfo") as dns:
            for value in invalid:
                with self.subTest(value=value), self.assertRaises(OSError):
                    lan.Transport(device).join(value, "receive")
            with self.assertRaises(OSError):
                lan.Transport(device).join(invitation(), "other")
            dial.assert_not_called()
            dns.assert_not_called()

    def test_host_must_select_a_current_interface(self):
        with patch.object(lan, "_desktop_networks", return_value=[(str(NETWORK), 2)]), \
                patch.object(socket, "socket") as listen:
            for address in ("0.0.0.0", LOOPBACK, "192.168.10.129", "localhost"):
                with self.subTest(address=address), self.assertRaises(OSError):
                    lan.Transport().host(address, "send")
            listen.assert_not_called()

    def test_shared_invitation_parser_and_explicit_join_interface(self):
        ip, port, remote, *_ = lan.parse_invitation(invitation())
        self.assertEqual((str(ip), port, remote), ("192.168.10.129", 54321, "send"))
        for value in [invitation("127.0.0.1"), invitation("10.1.1.999"), invitation(port="80"), {}]:
            with self.assertRaises(lan.TransportError):
                lan.parse_invitation(value)
        choices = [(str(NETWORK), 2), ("192.168.10.131/25", 3)]
        with patch.object(lan, "_desktop_networks", return_value=choices):
            for local in [None, LOCAL, "192.168.10.250"]:
                link = lan.Transport()
                with patch.object(link, "_open", side_effect=OSError) as dial, self.assertRaises(OSError):
                    link.join(invitation(), "receive", local)
                if local == LOCAL:
                    dial.assert_called_once_with((NETWORK, 2), False)
                else:
                    dial.assert_not_called()

    def test_android_must_bind_the_selected_network_before_connecting(self):
        device = Mock()
        device.transferNetworks.return_value = json.dumps([str(NETWORK)])
        device.bindTransferSocket.return_value = False
        with patch.object(socket, "socket") as factory:
            factory.return_value.fileno.return_value = 42
            with self.assertRaises(OSError):
                lan.Transport(device).join(invitation(), "receive")
            device.bindTransferSocket.assert_called_once_with(42, LOCAL)
            factory.return_value.connect.assert_not_called()
            factory.return_value.connect_ex.assert_not_called()
            factory.return_value.close.assert_called_once()

    @unittest.skipUnless(sys.platform in ("win32", "darwin"), "Native desktop only")
    def test_native_adapter_inventory_and_loopback_interface_option(self):
        from desktop import image_network

        for local, index in lan._networks(None):
            self.assertTrue(lan._private(local.ip))
            self.assertGreater(index, 0)
        route = image_network._windows_route if sys.platform == "win32" else image_network._mac_route
        index = route(LOOPBACK)[0]
        with socket.socket() as tcp:
            lan._bind_interface(tcp, index)
            option = 25 if sys.platform == "darwin" else 31
            self.assertEqual(tcp.getsockopt(socket.IPPROTO_IP, option), index)


class SessionTests(unittest.TestCase):
    def setUp(self):
        # Keep the policy override entirely in tests. CI needs no LAN or DNS.
        self.networks = self.enterContext(patch.object(lan, "_desktop_networks",
                                                       return_value=[(LOOPBACK + "/8", 1)]))
        self.enterContext(patch.object(lan, "_private", return_value=True))
        self.enterContext(patch.object(lan, "_peer", return_value=True))
        self.enterContext(patch.object(lan, "_bind_interface"))
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=1))
        self.server = lan.Transport()
        self.client = lan.Transport()
        self.addCleanup(self.server.close)
        self.addCleanup(self.client.close)
        self.invite = self.server.host(LOOPBACK, "send")
        self.port = int(self.invite.split(":")[2])

    def pair(self):
        accepted = self.pool.submit(self.server.accept)
        code = self.client.join(self.invite, "receive")
        self.assertRegex(code, r"^[0-9]{6}$")
        self.assertEqual(accepted.result(timeout=5), code)

    def assert_listener_closed(self):
        with self.assertRaises(OSError):
            socket.create_connection((LOOPBACK, self.port), timeout=1).close()

    def test_one_pair_per_invite_and_bidirectional_frames(self):
        self.pair()
        self.assert_listener_closed()
        with self.assertRaises(OSError):
            lan.Transport().join(self.invite, "receive")
        self.client.send({"type": "confirm"})
        self.server.check()
        self.assertEqual(self.server.recv(), {"type": "confirm"})
        self.server.send({"items": [{"name": "合成数据"}]})
        self.assertEqual(self.client.recv(), {"items": [{"name": "合成数据"}]})

    def test_new_invitation_rotates_both_certificate_and_token(self):
        self.server.close()
        other = lan.Transport()
        self.addCleanup(other.close)
        new = other.host(LOOPBACK, "receive")
        self.assertNotEqual(self.invite.split(":")[4], new.split(":")[4])
        self.assertNotEqual(self.invite.split(":")[5], new.split(":")[5])
        accepted = self.pool.submit(other.accept)
        code = self.client.join(new, "send")
        self.assertEqual(accepted.result(timeout=5), code)

    def test_android_client_binds_before_a_real_handshake_without_cryptography(self):
        device = Mock()
        device.transferNetworks.return_value = json.dumps([LOOPBACK + "/8"])
        device.bindTransferSocket.return_value = True
        client = lan.Transport(device)
        self.addCleanup(client.close)
        accepted = self.pool.submit(self.server.accept)
        with patch.dict(sys.modules, {"cryptography": None}):
            code = client.join(self.invite, "receive")
        self.assertEqual(accepted.result(timeout=5), code)
        self.assertEqual(device.bindTransferSocket.call_args.args[1], LOOPBACK)
        device.transferNetworks.return_value = "[]"
        with self.assertRaises(lan.TransportError):
            client.check()
        self.assert_disconnected(self.server)

    def test_wrong_fingerprint_aborts_before_writing_the_nonce(self):
        accepted = self.pool.submit(self.server.accept)
        fields = self.invite.split(":")
        fields[4] = "0" * 64
        with patch.object(lan, "_encode", wraps=lan._encode) as encode:
            with self.assertRaises(OSError):
                self.client.join(":".join(fields), "receive")
            with self.assertRaises(lan.TransportError):
                accepted.result(timeout=5)
            encode.assert_not_called()
        self.assert_listener_closed()

    def test_wrong_token_and_tampered_direction_fail_on_the_listener(self):
        fields = self.invite.split(":")
        fields[5] = "0" * 64
        self.reject_pair(":".join(fields), "receive")
        self.server = lan.Transport()
        self.addCleanup(self.server.close)
        self.client = lan.Transport()
        self.addCleanup(self.client.close)
        self.invite = self.server.host(LOOPBACK, "receive")
        self.port = int(self.invite.split(":")[2])
        self.reject_pair(self.invite.replace(":receive:", ":send:"), "receive")

    def reject_pair(self, invite, direction):
        accepted = self.pool.submit(self.server.accept)
        with self.assertRaises(OSError):
            self.client.join(invite, direction)
        with self.assertRaises(lan.TransportError):
            accepted.result(timeout=5)
        self.assert_listener_closed()

    def test_120_seconds_closes_an_unused_invite(self):
        with patch.object(lan.time, "monotonic", return_value=time.monotonic() + 121):
            with self.assertRaises(OSError):
                self.server.accept()
        self.assert_listener_closed()

    def test_300_seconds_is_an_absolute_limit_even_with_activity(self):
        self.pair()
        now = time.monotonic()
        with patch.object(lan.time, "monotonic", return_value=now + 250):
            self.server.send({"type": "confirm"})
            self.client.recv()
        with patch.object(lan.time, "monotonic", return_value=now + 301):
            with self.assertRaises(OSError):
                self.client.check()

    def test_lost_receipt_closes_tls_but_retains_the_network_watch_during_import(self):
        self.pair()
        with patch.object(self.client, "_write", side_effect=ConnectionResetError):
            self.client.finish_receive()
        self.assertIsNone(self.client._conn)
        self.assert_disconnected(self.server)
        self.client.check()
        self.networks.return_value = []
        with self.assertRaisesRegex(lan.TransportError, "局域网"):
            self.client.check()

    def test_expiry_during_receipt_is_not_a_lost_acknowledgement(self):
        self.pair()
        with patch.object(lan.time, "monotonic", return_value=time.monotonic() + 301):
            with self.assertRaisesRegex(lan.TransportError, "超时"):
                self.client.finish_receive()
        self.assert_disconnected(self.server)

    def test_network_switch_or_peer_close_invalidates_the_connection(self):
        self.pair()
        self.networks.return_value = [(LOOPBACK + "/8", 2)]
        with self.assertRaises(OSError):
            self.server.check()
        self.networks.return_value = [(LOOPBACK + "/8", 1)]
        self.assert_disconnected(self.client)

    def assert_disconnected(self, transport):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                transport.check()
            except OSError:
                return
            time.sleep(0.01)
        self.fail("check() did not observe EOF")

    def interrupt_wait(self, operation):
        started = threading.Event()
        original = self.server._wait

        def wait(tcp, writing):
            started.set()
            return original(tcp, writing)

        with patch.object(self.server, "_wait", wait):
            pending = self.pool.submit(operation)
            self.assertTrue(started.wait(2))
            self.server.close()
            self.server.close()
            with self.assertRaises(lan.TransportError):
                pending.result(timeout=3)

    def test_close_interrupts_a_blocked_accept(self):
        self.interrupt_wait(self.server.accept)
        self.assert_listener_closed()

    def test_close_interrupts_blocked_handshake_and_closes_the_port(self):
        with socket.create_connection((LOOPBACK, self.port), timeout=2) as raw:
            raw.sendall(b"\x16")
            self.interrupt_wait(self.server.accept)
        self.assert_listener_closed()

    def test_close_interrupts_a_blocked_read(self):
        self.pair()
        self.interrupt_wait(self.server.recv)
        self.assert_disconnected(self.client)

    def test_frame_limit_counts_utf8_bytes_and_preserves_a_queued_frame(self):
        self.pair()
        full = {"x": "A" * (65536 - len(b'{"x":""}'))}
        sending = self.pool.submit(self.server.send, full)
        self.client.check()
        self.assertEqual(self.client.recv(), full)
        sending.result(timeout=3)
        with self.assertRaises(OSError):
            self.server.send({"x": "界" * 22000})

    def test_invalid_json_is_never_returned_or_echoed_in_errors(self):
        for value in (b"[]", b"null", b'{"x":NaN}', b'{"a":{"x":1,"x":2}}',
                      b'{"x":Infinity}', b'{"x":1e999}', b'{"x":"\\ud800"}',
                      b'{"x":"\xff"}', b'{"x":"SECRET"} trailing',
                      b'{"x":' + b'[' * 1200 + b']' * 1200 + b'}'):
            with self.subTest(value=value[:32]), self.assertRaises(OSError) as error:
                lan._decode(value)
            self.assertNotIn("SECRET", str(error.exception))
        for value in ([], {"x": float("nan")}, {"x": {1: "key"}}, {"x": "\ud800"}):
            with self.subTest(value=value), self.assertRaises(OSError):
                lan._encode(value)

    def test_oversized_incoming_header_aborts_without_waiting_for_body(self):
        self.pair()
        self.server._conn.sendall(struct.pack("!I", 65537))
        pending = self.pool.submit(self.client.recv)
        with self.assertRaises(lan.TransportError):
            pending.result(timeout=3)
        self.assert_disconnected(self.server)

    def test_invalid_frame_during_user_input_ends_the_session(self):
        self.pair()
        self.client._conn.sendall(struct.pack("!I", 0))
        self.assert_disconnected(self.server)
        self.assert_disconnected(self.client)
