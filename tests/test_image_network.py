"""Desktop route selection. Native tests inspect loopback without dialing a peer."""
import socket
import struct
import sys
import unittest
from unittest.mock import Mock, patch

from desktop import image_network


class TunnelTests(unittest.TestCase):
    def test_mac_requires_a_tunnel_and_pins_the_index(self):
        tcp = Mock()
        tcp.getsockopt.return_value = 8
        with patch.object(sys, "platform", "darwin"), patch.object(image_network, "_mac_route") as route:
            route.return_value = (8, "en0")
            self.assertIsNone(image_network.tunnel("198.18.0.7"))
            route.return_value = (8, "utun5")
            self.assertEqual(image_network.tunnel("198.18.0.7"), 8)
            self.assertTrue(image_network.bind(tcp, "198.18.0.7", 8))
            tcp.setsockopt.assert_called_once_with(socket.IPPROTO_IP, 25, 8)
            route.return_value = (9, "utun6")
            self.assertFalse(image_network.bind(tcp, "198.18.0.7", 8))
            tcp.setsockopt.assert_called_once()

    def test_windows_rejects_ordinary_interfaces_and_binds_in_network_byte_order(self):
        tcp = Mock()
        tcp.getsockopt.return_value = 19
        with patch.object(sys, "platform", "win32"), patch.object(image_network, "_windows_route") as route:
            for kind, description in ((6, "Ethernet"), (53, "Virtual adapter"), (24, "Loopback")):
                route.return_value = (19, kind, description)
                self.assertIsNone(image_network.tunnel("198.18.0.7"))
            route.return_value = (19, 53, "Wintun Userspace Tunnel")
            self.assertTrue(image_network.bind(tcp, "198.18.0.7", 19))
            tcp.setsockopt.assert_called_once_with(socket.IPPROTO_IP, 31, struct.pack("!I", 19))
            tcp.getsockopt.return_value = 0
            self.assertFalse(image_network.bind(tcp, "198.18.0.7", 19))
            tcp.getsockopt.return_value = 19
            route.side_effect = [(19, 131, "Tunnel"), (30, 131, "Tunnel")]
            self.assertFalse(image_network.bind(tcp, "198.18.0.7", 19))

    @unittest.skipUnless(sys.platform in ("win32", "darwin"), "Native desktop only")
    def test_system_loopback_route_and_real_socket_option(self):
        route = image_network._windows_route if sys.platform == "win32" else image_network._mac_route
        index = route("127.0.0.1")[0]
        self.assertGreater(index, 0)
        self.assertIsNone(image_network.tunnel("127.0.0.1"))
        with socket.socket() as tcp, patch.object(image_network, "tunnel", return_value=index):
            self.assertTrue(image_network.bind(tcp, "198.18.0.7", index))
            if sys.platform == "win32":
                self.assertEqual(tcp.getsockopt(socket.IPPROTO_IP, 31), index)
            else:
                self.assertEqual(tcp.getsockopt(socket.IPPROTO_IP, 25), index)
