"""Simulated GitHub Releases responses and download streams; no network, no installers run."""
import hashlib
import io
import json
import unittest
from unittest.mock import patch

from desktop import updates
from desktop.version import REPOSITORY, VERSION

API_HOST = "api.github.com"
RELEASES_TARGET = f"/repos/{REPOSITORY}/releases?per_page=100"


def download_url(name, tag="v1.0.0", host="github.com", repo=None):
    repo = REPOSITORY if repo is None else repo
    if host == "github.com":
        return f"https://github.com/{repo}/releases/download/{tag}/{name}"
    return f"https://{host}/{repo}/{tag}/{name}"


def asset_payload(name, body=b"installer", **overrides):
    entry = {
        "name": name,
        "size": len(body),
        "digest": "sha256:" + hashlib.sha256(body).hexdigest(),
        "browser_download_url": download_url(name),
    }
    entry.update(overrides)
    return entry


def release_payload(tag, assets=(), draft=False, prerelease=False):
    assets = [dict(a, browser_download_url=download_url(a["name"], tag))
              if a.get("browser_download_url") == download_url(a["name"]) else a for a in assets]
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease, "assets": assets}


class FakeResponse:
    def __init__(self, status=200, body=b"", headers=None, error=None):
        self.status = status
        self.body = body
        self.headers = {key.lower(): value for key, value in (headers or {}).items()}
        self.error = error
        self.offset = 0
        self.closed = False

    def getheader(self, name):
        return self.headers.get(name.lower())

    def read(self, amount=-1):
        if self.error is not None:
            raise self.error
        if amount is None or amount < 0:
            chunk = self.body[self.offset:]
        else:
            chunk = self.body[self.offset:self.offset + amount]
        self.offset += len(chunk)
        return chunk

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, client, host, timeout):
        self.client = client
        self.host = host
        self.timeout = timeout
        self.closed = False

    def request(self, method, target, headers=None):
        self.client.requests.append((self.host, method, target, dict(headers or {})))
        if self.client.request_error is not None:
            raise self.client.request_error

    def getresponse(self):
        if not self.client.responses:
            raise AssertionError(f"unexpected HTTP request to {self.host}")
        item = self.client.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        self.client.served.append(item)
        return item

    def close(self):
        self.closed = True


class FakeHTTP:
    def __init__(self):
        self.responses = []
        self.requests = []
        self.connections = []
        self.served = []
        self.request_error = None

    def connect(self, host, timeout):
        connection = FakeConnection(self, host, timeout)
        self.connections.append(connection)
        return connection


class UpdatesTest(unittest.TestCase):
    def setUp(self):
        self.http = FakeHTTP()
        patcher = patch.object(updates, "_connect", side_effect=self._connect)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _connect(self, host, timeout):
        return self.http.connect(host, timeout)

    def add_json(self, payload, status=200):
        body = json.dumps(payload).encode("utf-8")
        response = FakeResponse(status, body, {"Content-Length": str(len(body))})
        self.http.responses.append(response)
        return response

    def assert_network_closed(self):
        self.assertEqual(self.http.responses, [])
        for connection in self.http.connections:
            self.assertTrue(connection.closed)
        for response in self.http.served:
            self.assertTrue(response.closed)
        for _host, _method, _target, headers in self.http.requests:
            keys = {key.lower() for key in headers}
            self.assertFalse(keys & {"authorization", "cookie", "proxy-authorization"})

    def check_with(self, channel, platform, *releases):
        self.add_json(list(releases))
        result = updates.check(channel, platform)
        self.assert_network_closed()
        self.assertEqual(self.http.requests[0][:3], (API_HOST, "GET", RELEASES_TARGET))
        return result

    def assert_check_error(self, channel="stable", platform="macos"):
        with self.assertRaises(updates.UpdateError) as caught:
            updates.check(channel, platform)
        self.assertRegex(str(caught.exception), r"[一-鿿]")
        self.assert_network_closed()
        return caught.exception

    def make_asset(self, body=b"hello world", name="Foldmail-1.0.0-Android.apk", **overrides):
        return updates.Asset(
            name=name,
            size=overrides.get("size", len(body)),
            url=overrides.get("url", download_url(name)),
            sha256=overrides.get("sha256", hashlib.sha256(body).hexdigest()),
        )

    def test_stable_channel_filters_drafts_invalid_and_prereleases(self):
        release = self.check_with(
            "stable", "macos",
            release_payload("v99.0.0", draft=True),
            release_payload("v1.2"),
            release_payload("v8.8.8", prerelease=True),
            release_payload("v7.7.7-beta.1"),
            release_payload("v2.0.0"),
            "not a release",
        )
        self.assertEqual(
            (release.version, release.tag, release.prerelease, release.newer),
            ("2.0.0", "v2.0.0", False, True),
        )
        self.assertIsNone(release.asset)

    def test_preview_channel_selects_by_semver_and_accepts_prereleases(self):
        release = self.check_with(
            "preview", "windows",
            release_payload("v0.3.9"),
            release_payload("v0.3.10-beta.2"),
            release_payload("v0.3.10-beta.10"),
            release_payload("v0.3.10-rc.1"),
            release_payload("v0.3.10-alpha"),
        )
        self.assertEqual(release.version, "0.3.10-rc.1")
        self.assertEqual(release.tag, "v0.3.10-rc.1")
        self.assertTrue(release.prerelease)
        self.assertTrue(release.newer)

        numeric = self.check_with(
            "stable", "macos",
            release_payload("v0.9.9"),
            release_payload("v0.10.0"),
        )
        self.assertEqual(numeric.version, "0.10.0")

        promoted = self.check_with(
            "preview", "macos",
            release_payload("v1.2.3-rc.1"),
            release_payload("v1.2.3"),
        )
        self.assertEqual(promoted.version, "1.2.3")
        self.assertFalse(promoted.prerelease)

    def test_prerelease_flag_excludes_stable_and_marks_preview(self):
        flagged = release_payload("v1.0.0", prerelease=True)
        self.assertIsNone(self.check_with("stable", "android", flagged))
        release = self.check_with("preview", "android", flagged)
        self.assertEqual(release.version, "1.0.0")
        self.assertTrue(release.prerelease)
        self.assertTrue(release.newer)

    def test_build_metadata_ignored_and_older_or_equal_not_newer(self):
        tag = f"v{VERSION}+build.9"
        equal = self.check_with("preview", "macos", release_payload(tag))
        self.assertEqual(equal.version, VERSION)
        self.assertEqual(equal.tag, tag)
        self.assertFalse(equal.newer)

        older = self.check_with("stable", "macos", release_payload("v0.0.1"))
        self.assertEqual(older.version, "0.0.1")
        self.assertFalse(older.newer)

    def test_empty_channel_returns_none(self):
        self.assertIsNone(self.check_with(
            "stable", "macos",
            release_payload("v9.9.9-beta.1"),
            release_payload("v9.9.8", draft=True),
            release_payload("v9.9.7-not-semver"),
        ))
        self.assertIsNone(self.check_with("preview", "android"))

    def test_platform_asset_names_and_macos_preference(self):
        name = "Foldmail-0.3.4"
        dmg_body, zip_body, exe_body = b"dmg-bytes", b"zip-bytes", b"exe-bytes"
        assets = [
            asset_payload(f"{name}-macOS-arm64.zip", zip_body),
            asset_payload(f"{name}-macOS-arm64.dmg", dmg_body),
            asset_payload(f"{name}-Windows-x64-Setup.exe", exe_body),
        ]
        release = release_payload("v0.3.4", assets)

        with patch.object(updates, "VERSION", "0.3.4-beta.2"):
            mac = self.check_with("stable", "macos", release)
        self.assertEqual(mac.asset.name, f"{name}-macOS-arm64.dmg")
        self.assertEqual(mac.asset.size, len(dmg_body))
        self.assertEqual(mac.asset.url, download_url(f"{name}-macOS-arm64.dmg", "v0.3.4"))
        self.assertTrue(mac.newer)
        self.assertEqual(mac.asset.sha256, hashlib.sha256(dmg_body).hexdigest())

        windows = self.check_with("stable", "windows", release)
        self.assertEqual(windows.asset.name, f"{name}-Windows-x64-Setup.exe")
        self.assertEqual(windows.asset.sha256, hashlib.sha256(exe_body).hexdigest())

        android = self.check_with("stable", "android", release)
        self.assertIsNone(android.asset)

    def test_prerelease_assets_accept_full_suffix_and_numeric_only_names(self):
        full = "Foldmail-0.3.4-beta.1-Android.apk"
        numeric = "Foldmail-0.3.4-Android.apk"
        full_release = release_payload("v0.3.4-beta.1", [asset_payload(full, b"apk")])
        selected = self.check_with("preview", "android", full_release)
        self.assertEqual(selected.asset.name, full)
        self.assertTrue(selected.prerelease)

        legacy_release = release_payload("v0.3.4-beta.1", [asset_payload(numeric, b"legacy")])
        legacy = self.check_with("preview", "android", legacy_release)
        self.assertEqual(legacy.asset.name, numeric)

        old = release_payload("v0.3.3", [asset_payload(
            "Foldmail-0.3.3-Windows-x64-Setup.exe", b"old")])
        old_select = self.check_with("stable", "windows", old)
        self.assertEqual(old_select.asset.name, "Foldmail-0.3.3-Windows-x64-Setup.exe")

    def test_missing_or_invalid_asset_metadata_yields_no_asset(self):
        name = "Foldmail-1.0.0-Android.apk"
        body = b"apk"
        good = asset_payload(name, body)
        changes = [
            {"digest": None},
            {"digest": "sha256:1234"},
            {"digest": "md5:" + "a" * 32},
            {"size": 0},
            {"size": "3"},
            {"size": True},
            {"size": updates.MAX_ASSET_BYTES + 1},
            {"browser_download_url": "https://evil.example/" + name},
            {"browser_download_url": f"http://github.com/{REPOSITORY}/releases/download/v1.0.0/{name}"},
            {"browser_download_url": f"https://user:pass@github.com/{REPOSITORY}/releases/download/v1.0.0/{name}"},
            {"browser_download_url": download_url(name, repo="other/repo")},
            {"browser_download_url": f"https://github.com/{REPOSITORY}/releases/download/../{name}"},
            {"browser_download_url": None},
            {"browser_download_url": download_url(name, tag="v9.0.0")},
            {"browser_download_url": download_url("another.apk")},
            {"state": "starter"},
        ]
        for change in changes:
            with self.subTest(change=change):
                self.http = FakeHTTP()
                entry = dict(good)
                entry.update(change)
                release = self.check_with("stable", "android",
                                          release_payload("v1.0.0", [entry]))
                self.assertIsNone(release.asset)

    def test_macos_falls_back_to_zip_when_dmg_cannot_be_verified(self):
        zip_entry = asset_payload("Foldmail-1.0.0-macOS-arm64.zip", b"zip")
        dmg_entry = asset_payload("Foldmail-1.0.0-macOS-arm64.dmg", b"dmg", digest=None)
        release = self.check_with("stable", "macos",
                                  release_payload("v1.0.0", [dmg_entry, zip_entry]))
        self.assertEqual(release.asset.name, "Foldmail-1.0.0-macOS-arm64.zip")

    def test_check_follows_only_fixed_api_https_redirects(self):
        self.http.responses.append(FakeResponse(
            302, b"", {"Location": f"https://{API_HOST}{RELEASES_TARGET}"}))
        release = self.check_with("stable", "macos", release_payload("v99.0.0"))
        self.assertEqual(release.version, "99.0.0")
        self.assertEqual(len(self.http.requests), 2)

        targets = [
            "https://evil.example/releases",
            f"http://{API_HOST}{RELEASES_TARGET}",
            f"https://{API_HOST}/repos/other/repo/releases",
            f"https://user:pass@{API_HOST}{RELEASES_TARGET}",
            "",
        ]
        for target in targets:
            with self.subTest(target=target):
                self.http = FakeHTTP()
                self.http.responses.append(FakeResponse(301, b"", {"Location": target}))
                self.assert_check_error()

    def test_check_reports_bad_responses_and_network_failures(self):
        responses = [
            FakeResponse(500, b"oops"),
            FakeResponse(302, b""),
            FakeResponse(200, b"not json"),
            FakeResponse(200, b'{"not": "a list"}'),
            FakeResponse(200, b"[" + b"x" * (updates.MAX_API_BYTES + 1) + b"]"),
            FakeResponse(200, b"[]", {"Content-Length": str(updates.MAX_API_BYTES + 1)}),
            FakeResponse(200, b"[]", {"Content-Length": "abc"}),
            FakeResponse(200, b"[]", {"Content-Length": "99"}),
            FakeResponse(200, b"[]", error=OSError("reset")),
            FakeResponse(200, b"[]", error=TimeoutError("slow")),
            TimeoutError("timed out"),
            OSError("offline"),
        ]
        for item in responses:
            with self.subTest(item=item):
                self.http = FakeHTTP()
                self.http.responses.append(item)
                self.assert_check_error()

        self.http = FakeHTTP()
        for _ in range(updates.MAX_REDIRECTS + 1):
            self.http.responses.append(FakeResponse(
                302, b"", {"Location": f"https://{API_HOST}{RELEASES_TARGET}"}))
        self.assert_check_error()

        self.http = FakeHTTP()
        self.http.request_error = OSError("offline")
        self.assert_check_error()

    def test_rate_limit_is_reported_separately_from_an_empty_release_list(self):
        for code in (403, 429):
            self.http.responses.append(FakeResponse(code, headers={"X-RateLimit-Remaining": "0"}))
            self.http.responses.append(FakeResponse(503))
            self.assertIn("请求次数", str(self.assert_check_error()))

    def test_rate_limit_can_use_github_public_release_metadata(self):
        page = f"""
        <section data-release-anchor="release-v2.0.0">
        <a href="/{REPOSITORY}/releases/tag/v2.0.0">Preview</a>
        <span class="Label Label--warning">Pre-release</span></section>
        <section data-release-anchor="release-v1.0.0">
        <a href="/{REPOSITORY}/releases/tag/v1.0.0">Stable</a>
        <a href="/{REPOSITORY}/releases/latest">Latest</a>
        <div data-test-selector="body-content"><a href="/other/releases/tag/v9.0.0">untrusted</a></div>
        </section>"""
        for channel, tag in (("stable", "v1.0.0"), ("preview", "v2.0.0")):
            name = f"Foldmail-{tag[1:]}-Android.apk"
            body = b"installer"
            digest = hashlib.sha256(body).hexdigest()
            fragment = f"""
            <li><a href="/{REPOSITORY}/releases/download/{tag}/wrong.apk">other</a>
              <clipboard-copy value="sha256:{'1' * 64}"></clipboard-copy></li>
            <li><a href="/{REPOSITORY}/releases/download/{tag}/{name}">download</a>
              <clipboard-copy value="sha256:{digest}"></clipboard-copy></li>"""
            self.http.responses.extend([
                FakeResponse(403, headers={"X-RateLimit-Remaining": "0"}),
                FakeResponse(body=page.encode()), FakeResponse(body=fragment.encode()),
                FakeResponse(302, headers={"Location": "https://release-assets.githubusercontent.com/file"}),
                FakeResponse(headers={"Content-Length": str(len(body))}), FakeResponse(body=body)])
            result = updates.check(channel, "android")
            self.assertEqual(result.tag, tag)
            self.assertEqual(result.asset.name, name)
            self.assertEqual(result.asset.sha256, digest)
            self.assertEqual(result.asset.size, len(body))
            self.assertEqual(self.http.requests[-1][1], "HEAD")
            updates.download(result.asset, io.BytesIO(), lambda: False)
            self.assert_network_closed()

    def test_rejects_invalid_channel_and_platform(self):
        for channel, platform in (("beta", "macos"), ("stable", "linux"),
                                  ("preview", "ios"), (None, "macos")):
            with self.subTest((channel, platform)):
                with self.assertRaises(updates.UpdateError):
                    updates.check(channel, platform)
        self.assertEqual(self.http.requests, [])

    def test_release_url_is_built_from_fixed_repository(self):
        base = f"https://github.com/{REPOSITORY}/releases"
        self.assertEqual(updates.release_url(), base)
        release = updates.Release("0.3.4-beta.1", "v0.3.4-beta.1", True, True, None)
        self.assertEqual(updates.release_url(release), base + "/tag/v0.3.4-beta.1")
        self.assertEqual(updates.release_url(None), base)
        build = updates.Release("1.0.0", "v1.0.0+build.1", False, True, None)
        self.assertEqual(updates.release_url(build), base + "/tag/v1.0.0%2Bbuild.1")
        evil = updates.Release("x", "v1.0.0/../../evil?x=y", False, False, None)
        self.assertEqual(updates.release_url(evil), base)

    def test_download_follows_github_redirect_verifies_and_keeps_stream_open(self):
        body = b"update-binary" * 100
        asset = self.make_asset(body)
        self.http.responses.extend([
            FakeResponse(302, b"", {
                "Location": f"https://release-assets.githubusercontent.com/asset/123?token=abc"}),
            FakeResponse(200, body, {"Content-Length": str(len(body))}),
        ])
        stream = io.BytesIO()
        updates.download(asset, stream, lambda: False)
        self.assertEqual(stream.getvalue(), body)
        self.assertFalse(stream.closed)
        self.assert_network_closed()
        self.assertEqual(
            [request[:3] for request in self.http.requests],
            [
                ("github.com", "GET",
                 f"/{REPOSITORY}/releases/download/v1.0.0/{asset.name}"),
                ("release-assets.githubusercontent.com", "GET", "/asset/123?token=abc"),
            ],
        )

    def test_download_accepts_direct_asset_host(self):
        body = b"direct"
        name = "Foldmail-1.0.0-Android.apk"
        asset = updates.Asset(
            name, len(body),
            f"https://objects.githubusercontent.com/assets/{name}",
            hashlib.sha256(body).hexdigest(),
        )
        self.http.responses.append(FakeResponse(200, body, {"Content-Length": str(len(body))}))
        stream = io.BytesIO()
        updates.download(asset, stream, lambda: False)
        self.assertEqual(stream.getvalue(), body)
        self.assertEqual(self.http.requests[0][0], "objects.githubusercontent.com")
        self.assert_network_closed()

    def test_slow_download_reports_short_reads_before_the_full_buffer_arrives(self):
        class Trickle(FakeResponse):
            def read1(self, amount):
                return super().read(2)

            def read(self, amount):
                raise AssertionError("waiting for 64 KiB hides small bursts")

        self.http.responses.append(Trickle(body=b"abcde"))
        sizes = []
        stream = io.BytesIO()
        updates.download(self.make_asset(b"abcde"), stream, lambda: False, progress=sizes.append)
        self.assertEqual(sizes, [2, 4, 5])
        self.assertEqual(stream.getvalue(), b"abcde")
        self.assert_network_closed()

    def test_late_network_read_cannot_write_or_report_after_timeout(self):
        now = [0]

        class Late(FakeResponse):
            def read1(self, amount):
                now[0] = updates.DOWNLOAD_LIMIT + 1
                return super().read(amount)

        self.http.responses.append(Late(body=b"abc"))
        sizes = []
        stream = io.BytesIO()
        with patch.object(updates.time, "monotonic", side_effect=lambda: now[0]):
            with self.assertRaisesRegex(updates.UpdateError, "超时"):
                updates.download(self.make_asset(b"abc"), stream, lambda: False, progress=sizes.append)
        self.assertEqual((sizes, stream.getvalue()), ([], b""))
        self.assert_network_closed()

    def test_download_rejects_invalid_asset_or_untrusted_start_url(self):
        stream = io.BytesIO()
        bad_assets = [
            None,
            self.make_asset(url="https://evil.example/file"),
            self.make_asset(url=f"http://github.com/{REPOSITORY}/releases/download/v1.0.0/x"),
            self.make_asset(url=f"https://user:pass@github.com/{REPOSITORY}/releases/download/v1.0.0/x"),
            self.make_asset(url=download_url("x", repo="other/repo")),
            self.make_asset(url=f"https://github.com/{REPOSITORY}/releases/download/v1.0.0/../secret"),
            self.make_asset(url=f"https://github.com/{REPOSITORY}/tag/v1.0.0"),
            self.make_asset(url="file:///etc/passwd"),
            self.make_asset(sha256="xyz"),
            self.make_asset(sha256="a" * 63),
            self.make_asset(size=0),
            self.make_asset(size=True),
            self.make_asset(size=updates.MAX_ASSET_BYTES + 1),
        ]
        for item in bad_assets:
            with self.subTest(item=item):
                with self.assertRaises(updates.UpdateError):
                    updates.download(item, stream, lambda: False)
        self.assertEqual(self.http.requests, [])
        self.assertEqual(stream.getvalue(), b"")
        self.assertFalse(stream.closed)

    def test_download_rejects_untrusted_redirects(self):
        body = b"payload"
        asset = self.make_asset(body)
        targets = [
            "https://evil.example/file",
            "http://release-assets.githubusercontent.com/file",
            "https://user:pass@release-assets.githubusercontent.com/file",
            f"https://github.com/{REPOSITORY}/releases/download/v1.0.0/{asset.name}",
            "file:///etc/passwd",
            "",
        ]
        for target in targets:
            with self.subTest(target=target):
                self.http = FakeHTTP()
                self.http.responses.append(FakeResponse(302, b"", {"Location": target}))
                stream = io.BytesIO()
                with self.assertRaises(updates.UpdateError):
                    updates.download(asset, stream, lambda: False)
                self.assert_network_closed()
                self.assertEqual(stream.getvalue(), b"")
                self.assertFalse(stream.closed)

        self.http = FakeHTTP()
        for _ in range(updates.MAX_REDIRECTS + 1):
            self.http.responses.append(FakeResponse(
                302, b"", {"Location": "https://release-assets.githubusercontent.com/hop"}))
        with self.assertRaises(updates.UpdateError):
            updates.download(asset, io.BytesIO(), lambda: False)
        self.assert_network_closed()

    def test_download_reports_corrupt_incomplete_or_failed_transfers(self):
        body = b"0123456789"
        asset = self.make_asset(body)
        responses = [
            FakeResponse(404, b""),
            FakeResponse(200, body[:-1]),
            FakeResponse(200, body + b"x", {"Content-Length": str(len(body))}),
            FakeResponse(200, b"012345678X", {"Content-Length": str(len(body))}),
            FakeResponse(200, body, {"Content-Length": str(len(body) + 1)}),
            FakeResponse(200, body, {"Content-Length": "abc"}),
            FakeResponse(200, body, error=OSError("reset")),
            FakeResponse(200, body, error=TimeoutError("slow")),
            OSError("offline"),
            TimeoutError("connect timeout"),
        ]
        for response in responses:
            with self.subTest(response=response):
                self.http = FakeHTTP()
                self.http.responses.append(response)
                stream = io.BytesIO()
                with self.assertRaises(updates.UpdateError):
                    updates.download(asset, stream, lambda: False)
                self.assert_network_closed()
                self.assertFalse(stream.closed)

    def test_download_cancellation_and_write_failure_close_only_network(self):
        body = b"abcdefgh"
        asset = self.make_asset(body)
        with self.assertRaises(updates.UpdateError):
            updates.download(asset, io.BytesIO(), lambda: True)
        self.assertEqual(self.http.requests, [])
        self.assert_network_closed()

        self.http = FakeHTTP()
        self.http.responses.append(FakeResponse(200, body, {"Content-Length": str(len(body))}))
        state = {"cancel": False}

        class CancelStream:
            def __init__(self):
                self.data = bytearray()
                self.closed = False

            def write(self, chunk):
                self.data.extend(chunk)
                state["cancel"] = True

            def flush(self):
                pass

            def close(self):
                self.closed = True

        stream = CancelStream()
        with patch.object(updates, "CHUNK_SIZE", 4):
            with self.assertRaises(updates.UpdateError):
                updates.download(asset, stream, lambda: state["cancel"])
        self.assertEqual(bytes(stream.data), body[:4])
        self.assertFalse(stream.closed)
        self.assert_network_closed()

        self.http = FakeHTTP()
        self.http.responses.append(FakeResponse(200, body, {"Content-Length": str(len(body))}))

        class BrokenStream:
            closed = False

            def write(self, chunk):
                raise OSError("disk full")

            def flush(self):
                pass

            def close(self):
                self.closed = True

        broken = BrokenStream()
        with self.assertRaises(updates.UpdateError):
            updates.download(asset, broken, lambda: False)
        self.assertFalse(broken.closed)
        self.assert_network_closed()


if __name__ == "__main__":
    unittest.main()
