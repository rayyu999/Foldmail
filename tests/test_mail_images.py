"""Synthetic bitmaps and in-memory HTTPS responses only."""
import base64
import io
import socket
import ssl
import struct
import unittest
import zlib
from unittest.mock import Mock, call, patch

import mail_images


LIMIT = 3 * 1024 * 1024
URL = "https://images.example.org/path/banner.png"
PUBLIC = "93.184.216.34"


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(width=8, height=8, extra=b""):
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    pixels = zlib.compress(bytes((width + 1) * height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + extra
            + chunk(b"IDAT", pixels) + chunk(b"IEND", b""))


def jpeg(width=8, height=8):
    def segment(code, data):
        return b"\xff" + bytes([code]) + struct.pack(">H", len(data) + 2) + data

    # One grayscale block. Both Huffman tables have one single-bit code.
    table = b"\x01" + bytes(16)
    return (b"\xff\xd8" + segment(0xe0, b"JFIF\0\x01\x01\0\0\x01\0\x01\0\0")
            + segment(0xdb, b"\0" + b"\x01" * 64)
            + segment(0xc0, struct.pack(">BHHBBB", 8, height, width, 1, 1, 0x11) + b"\0")
            + segment(0xc4, b"\0" + table + b"\x10" + table)
            + segment(0xda, b"\x01\x01\0\0\x3f\0") + b"\x3f\xff\xd9")


def gif(frame_width=4, frame_height=4):
    return (b"GIF89a\x04\0\x04\0\x80\0\0" + bytes(3) + b"\xff" * 3
            + b"\x21\xf9\x04\0\0\0\0\0" + b"," + bytes(4)
            + struct.pack("<HH", frame_width, frame_height) + b"\0\x02\x0d"
            + b"\x04\x41\x10" * 4 + b"\x05\0;")


def webp(width=4, height=4, extra=b""):
    dimensions = (width - 1) | ((height - 1) << 14)
    frame = b"VP8L\x08\0\0\0\x2f" + struct.pack("<I", dimensions) + b"\x88\x88\x08"
    body = b"WEBP" + extra + frame
    return b"RIFF" + struct.pack("<I", len(body)) + body


def bmp(width=4, height=4, compression=0):
    pixels = bytes(48)
    header = struct.pack("<2sIII", b"BM", 54 + len(pixels), 0, 54)
    info = struct.pack("<IiiHHII", 40, width, height, 1, 24, compression, len(pixels))
    return header + info + bytes(16) + pixels


class ImageDataTest(unittest.TestCase):
    def test_mime_is_derived_from_the_bitmap(self):
        for mime, raw in (("png", png()), ("jpeg", jpeg()), ("gif", gif()), ("webp", webp()), ("bmp", bmp())):
            with self.subTest(mime=mime):
                self.assertEqual(mail_images.image_data(raw),
                                 f"data:image/{mime};base64," + base64.b64encode(raw).decode("ascii"))

    def test_rejects_active_content_truncation_and_invalid_metadata(self):
        for raw in (None, "", b"", b"<svg onload='alert(1)'/>", b"<html/>", b"%PDF",
                    png()[:24], png()[:-1], png() + b"<svg/>", jpeg()[:-3], gif()[:-1],
                    webp()[:-2], bmp()[:-1], bmp(compression=4), b"GIF87a" + bytes(50),
                    b"\xff\xd8\xff\xe0\0\0\xff\xd9"):
            with self.subTest(prefix=str(raw)[:32]):
                self.assertEqual(mail_images.image_data(raw), "")

    def test_limits_apply_to_frames_as_well_as_outer_dimensions(self):
        self.assertTrue(mail_images.image_data(png(4000, 4000)))
        # The WebP canvas claims 4x4 but its actual frame is much larger.
        canvas = b"VP8X\x0a\0\0\0" + bytes(4) + b"\x03\0\0\x03\0\0"
        for raw in (png(4001, 4000), jpeg(65535, 65535), gif(65535, 65535),
                    webp(16384, 16384), webp(5000, 5000, canvas), bmp(65535, -65535)):
            self.assertEqual(mail_images.image_data(raw), "")

    def test_rejects_tracking_pixels_and_one_pixel_strips(self):
        for raw in (png(1, 1), png(2, 2), png(900, 1), jpeg(1, 100), webp(1, 1),
                    gif().replace(b"\x04\0\x04\0", b"\x01\0\x01\0")):
            self.assertEqual(mail_images.image_data(raw), "")

    def test_byte_limit_includes_metadata(self):
        padding = LIMIT - len(png()) - 12
        self.assertTrue(mail_images.image_data(png(extra=chunk(b"tEXt", bytes(padding)))))
        self.assertEqual(mail_images.image_data(png(extra=chunk(b"tEXt", bytes(padding + 1)))), "")


def address(ip):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443)


def server(body=b"", status=200, headers="Content-Type: image/png\r\n"):
    reply = f"HTTP/1.1 {status} Test\r\n{headers}\r\n".encode("ascii") + body
    tls = Mock()
    tls.makefile.return_value = io.BytesIO(reply)
    return tls


class RemoteImageTest(unittest.TestCase):
    def setUp(self):
        self.dns = self.enterContext(patch.object(socket, "getaddrinfo", return_value=[address(PUBLIC)]))
        self.tcp = self.enterContext(patch.object(socket, "socket"))
        self.tcp.return_value.__enter__.return_value = self.tcp.return_value
        self.wrap = self.enterContext(patch.object(ssl.SSLContext, "wrap_socket", autospec=True))

    def test_pins_ip_and_authenticates_the_original_name_without_mail_headers(self):
        tls = self.wrap.return_value = server(png())
        self.assertEqual(mail_images.fetch_remote(URL + "?v=1#local"), png())
        self.assertEqual(self.dns.call_count, 1)
        self.assertEqual(self.dns.call_args.args[:2], ("images.example.org", 443))
        self.tcp.return_value.connect.assert_called_once_with((PUBLIC, 443))
        timeout = self.tcp.return_value.settimeout.call_args.args[0]
        self.assertTrue(0 < timeout <= 15)
        context = self.wrap.call_args.args[0]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(self.wrap.call_args.kwargs["server_hostname"], "images.example.org")
        request = tls.sendall.call_args.args[0].decode("ascii").lower()
        self.assertTrue(request.startswith("get /path/banner.png?v=1 http/1.1\r\n"))
        self.assertIn("\r\nhost: images.example.org\r\n", request)
        for field in ("cookie:", "authorization:", "referer:", "origin:", "x-account", "user-agent:"):
            self.assertNotIn(field, request)
        tls.close.assert_called()

    def test_rejects_unsafe_urls_before_dialing(self):
        for url in (None, "", "http://images.example.org/x", "file:///photo.png", "data:image/png,x",
                    "https://name:password@images.example.org/x", "https://@images.example.org/x",
                    "https://images.example.org:22/x", "https://images.example.org:99999/x",
                    "https://images.example.org%00.evil.example/x", "https://[fe80::1%25wlan0]/",
                    "https://images.example.org\\@public.example/", URL + "\r\nAuthorization: secret",
                    "https://127.0.0.1/x", "https://[::1]/x", URL + "a" * 8192):
            with self.subTest(url=str(url)[:60]):
                self.assertEqual(mail_images.fetch_remote(url), b"")
        self.tcp.assert_not_called()

    def test_rejects_non_public_or_mixed_dns_answers(self):
        for ip in ("0.0.0.0", "10.0.0.1", "100.64.0.1", "127.0.0.1", "169.254.169.254",
                   "172.16.1.1", "192.168.1.1", "192.0.2.1", "198.18.0.1", "224.0.0.1",
                   "240.0.0.1", "::", "::1", "::ffff:127.0.0.1", "64:ff9b::a00:1",
                   "2002:7f00:1::", "fc00::1", "fe80::1", "fec0::1", "ff02::1", "2001:db8::1"):
            with self.subTest(ip=ip):
                self.dns.return_value = [address(PUBLIC), address(ip)]
                self.assertEqual(mail_images.fetch_remote(URL), b"")
        self.tcp.assert_not_called()

    def vpn(self, *answers):
        device = Mock()
        device.bindImageVpn.return_value = True
        def reply(ips):
            records = []
            for ip in ips:
                record = Mock()
                record.getHostAddress.return_value = ip
                records.append(record)
            return records
        device.imageVpn.return_value.getAllByName.side_effect = [reply(ips) for ips in answers]
        return device

    def test_vpn_cannot_authorize_literals_private_hosts_or_ambiguous_dns(self):
        fake, check = "198.18.0.42", "198.18.0.9"
        for host in (fake, "127.0.0.1", "192.168.0.9", "0x7f.1", "printer.local", "router.lan",
                     "service.internal", "x.localhost", "x.home.arpa", "intranet", "example.test"):
            with self.subTest(host=host):
                device = self.vpn([fake], [check])
                self.assertFalse(mail_images.download("https://" + host + "/", device)[0])
        for answers in (([fake], [PUBLIC]), ([fake], [fake]), ([fake], ["10.0.0.1"]),
                        ([fake], [check, PUBLIC]), ([fake, PUBLIC], [check]), ([fake, "10.0.0.1"], [check]),
                        (["192.168.1.1"], [check]), (["198.18.0.1"], [check]), (["203.0.113.9"], [check, fake])):
            with self.subTest(answers=answers):
                self.assertEqual(mail_images.download(URL, self.vpn(*answers)), (b"", "address"))
        self.tcp.assert_not_called()
        self.dns.assert_not_called()

    def test_vpn_disconnection_and_certificate_failure_never_use_default_network(self):
        device = self.vpn(["198.18.0.4"], ["198.18.0.8"])
        device.bindImageVpn.return_value = False
        self.assertEqual(mail_images.download(URL, device), (b"", "network"))
        self.tcp.return_value.connect.assert_not_called()
        device = self.vpn(["198.19.0.4"], ["198.18.0.8"])
        self.wrap.side_effect = ssl.SSLCertVerificationError("private detail")
        self.assertEqual(mail_images.download(URL, device), (b"", "certificate"))
        self.tcp.return_value.connect.assert_called_once_with(("198.19.0.4", 443))
        self.dns.assert_not_called()

    def test_vpn_pins_each_hop_and_rejects_a_private_redirect(self):
        device = self.vpn(["198.18.0.9"], ["198.18.1.19"], ["192.168.0.1"])
        self.wrap.return_value = server(status=302, headers="Location: https://cdn.example.org/x\r\n")
        self.assertEqual(mail_images.download(URL, device), (b"", "address"))
        self.tcp.return_value.connect.assert_called_once_with(("198.18.0.9", 443))
        device.imageVpn.assert_called_once_with()
        self.dns.assert_not_called()

    def test_real_public_answer_on_vpn_needs_no_probe_and_no_direct_fallback(self):
        device = self.vpn([PUBLIC])
        self.wrap.return_value = server(png())
        self.assertEqual(mail_images.download(URL, device), (png(), ""))
        device.imageVpn.return_value.getAllByName.assert_called_once_with("images.example.org")
        device.bindImageVpn.assert_called_once()
        self.dns.assert_not_called()

    def test_desktop_fake_ip_uses_the_verified_interface_and_original_tls_name(self):
        device = Mock()
        device.imageVpn.return_value = None
        device.imageTunnel.return_value = 12
        device.bindImageTunnel.return_value = True
        self.dns.side_effect = [[address("198.18.0.42")], [address("198.18.1.8")]]
        self.wrap.return_value = server(png())
        self.assertEqual(mail_images.download(URL, device), (png(), ""))
        self.assertEqual(device.imageTunnel.call_args_list, [call("198.18.0.42"), call("198.18.1.8")])
        device.bindImageTunnel.assert_called_once_with(self.tcp.return_value, "198.18.0.42", 12)
        self.tcp.return_value.connect.assert_called_once_with(("198.18.0.42", 443))
        self.assertEqual(self.wrap.call_args.kwargs["server_hostname"], "images.example.org")

    def test_desktop_requires_a_matching_tunnel_and_fails_closed_on_route_change(self):
        for indices, bound in (([None], False), ([5, 9], True), ([5, 5], False)):
            device = Mock()
            device.imageVpn.return_value = None
            device.imageTunnel.side_effect = indices
            device.bindImageTunnel.return_value = bound
            self.dns.side_effect = [[address("198.18.0.42")], [address("198.18.1.8")]]
            self.assertEqual(mail_images.download(URL, device)[0], b"")
            self.tcp.return_value.connect.assert_not_called()

    def test_download_reports_only_fixed_failure_codes(self):
        for response, code in ((server(status=403), "server"), (server(b"bad content"), "bitmap"),
                               (server(png(1, 1)), "bitmap")):
            self.wrap.return_value = response
            self.assertEqual(mail_images.download(URL), (b"", code))

    def test_valid_redirect_resolves_again_and_drops_cookie_and_referrer(self):
        ip = "2606:4700:4700::1111"
        self.dns.side_effect = [[address(PUBLIC)], [address(ip)]]
        first = server(status=302, headers="Set-Cookie: secret=1\r\nLocation: //cdn.example.org/a\r\n")
        second = server(png())
        self.wrap.side_effect = [first, second]
        self.assertEqual(mail_images.fetch_remote(URL), png())
        self.assertEqual(self.tcp.return_value.connect.call_args_list, [call((PUBLIC, 443)), call((ip, 443))])
        self.assertEqual(self.wrap.call_args.kwargs["server_hostname"], "cdn.example.org")
        request = second.sendall.call_args.args[0].lower()
        self.assertIn(b"host: cdn.example.org", request)
        for secret in (b"secret", b"cookie:", b"authorization:", b"referer:", b"images.example.org"):
            self.assertNotIn(secret, request)

    def test_rechecks_same_host_after_relative_redirect(self):
        self.dns.side_effect = [[address(PUBLIC)], [address("10.0.0.1")]]
        self.wrap.return_value = server(status=307, headers="Location: ../new.png\r\n")
        self.assertEqual(mail_images.fetch_remote(URL), b"")
        self.assertEqual(self.dns.call_count, 2)
        self.assertEqual(self.tcp.call_count, 1)

    def test_redirect_cannot_downgrade_add_credentials_or_loop_forever(self):
        for target in ("http://images.example.org/x", "//127.0.0.1/x", "//secret@images.example.org/x"):
            self.tcp.reset_mock()
            self.wrap.return_value = server(status=301, headers=f"Location: {target}\r\n")
            self.assertEqual(mail_images.fetch_remote(URL), b"")
            self.assertEqual(self.tcp.call_count, 1)
        self.wrap.side_effect = [server(status=308, headers=f"Location: /{n}\r\n") for n in range(10)]
        self.wrap.reset_mock()
        self.assertEqual(mail_images.fetch_remote(URL), b"")
        self.assertLessEqual(self.wrap.call_count, 5)

    def test_rejects_error_pages_unsafe_payloads_and_misleading_sizes(self):
        for tls in (server(png(), 404), server(png(), 206), server(b"<svg/>"), server(png(1, 1)),
                    server(png(), headers="Content-Type: image/svg+xml\r\n"),
                    server(png(), headers="Content-Encoding: gzip\r\n"),
                    server(png(), headers="Content-Length: 99999999\r\n"),
                    server(png(), headers=f"Content-Length: {len(png()) + 1}\r\n"),
                    server(b"x" * (LIMIT + 1)), server(b"f\r\nshort", headers="Transfer-Encoding: chunked\r\n")):
            self.wrap.return_value = tls
            self.assertEqual(mail_images.fetch_remote(URL), b"")
            tls.close.assert_called()

    def test_chunked_image_without_declared_size(self):
        body = f"{len(png()):x}\r\n".encode("ascii") + png() + b"\r\n0\r\n\r\n"
        self.wrap.return_value = server(body, headers="Transfer-Encoding: chunked\r\n")
        self.assertEqual(mail_images.fetch_remote(URL), png())

    def test_oversized_body_stops_after_one_extra_byte(self):
        class MeasuredStream(io.BytesIO):
            def close(self):
                self.consumed = self.tell()
                super().close()

        header = b"HTTP/1.1 200 OK\r\n\r\n"
        stream = MeasuredStream(header + bytes(LIMIT + 4096))
        tls = self.wrap.return_value = server()
        tls.makefile.return_value = stream
        self.assertEqual(mail_images.fetch_remote(URL), b"")
        self.assertEqual(stream.consumed, len(header) + LIMIT + 1)

    def test_expired_budget_does_not_resolve_or_connect(self):
        with patch.object(mail_images, "_TIMEOUT", 0):
            self.assertEqual(mail_images.fetch_remote(URL), b"")
        self.dns.assert_not_called()
        self.tcp.assert_not_called()

    def test_network_and_certificate_errors_are_private(self):
        self.dns.side_effect = socket.gaierror("private DNS detail")
        self.assertEqual(mail_images.fetch_remote(URL), b"")
        self.tcp.assert_not_called()
        self.dns.side_effect = None
        self.wrap.side_effect = ssl.SSLCertVerificationError("private certificate detail")
        self.assertEqual(mail_images.fetch_remote(URL), b"")
        self.wrap.side_effect = None
        tls = self.wrap.return_value = server()
        tls.makefile.side_effect = TimeoutError("private timeout detail")
        self.assertEqual(mail_images.fetch_remote(URL), b"")
        tls.close.assert_called()
