"""Read public GitHub release headers and asset rows when the REST quota is exhausted."""
from html.parser import HTMLParser
from urllib.parse import unquote

from desktop.version import REPOSITORY

PREFIX = f"/{REPOSITORY}/releases/"


class ReleaseList(HTMLParser):
    def __init__(self):
        super().__init__()
        self.entries = []
        self.header = None
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "section":
            self.header = None
            self.anchor = attrs.get("data-release-anchor") or ""
        if not self.anchor:
            return
        if attrs.get("data-test-selector") == "body-content":
            self.anchor = None  # Never interpret release notes as metadata.
            return
        if tag == "a":
            path = attrs.get("href") or ""
            if path.startswith(PREFIX + "tag/") and self.header is None:
                name = unquote(path[len(PREFIX + "tag/"):])
                if self.anchor == "release-" + name:
                    self.header = {"tag_name": name, "draft": False, "prerelease": False, "latest": False}
                    self.entries.append(self.header)
            elif path == PREFIX + "latest" and self.header:
                self.header["latest"] = True
        if tag == "span" and self.header and "Label--warning" in (attrs.get("class") or "").split():
            self.header["prerelease"] = True

    def handle_endtag(self, tag):
        if tag == "section":
            self.anchor = self.header = None


class AssetList(HTMLParser):
    def __init__(self):
        super().__init__()
        self.digests = {}
        self.path = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "li":
            self.path = None
        elif tag == "a":
            self.path = attrs.get("href")
        elif tag == "clipboard-copy" and self.path:
            digest = attrs.get("value") or ""
            if digest.startswith("sha256:"):
                self.digests[self.path] = digest[7:]
                self.path = None

    def handle_endtag(self, tag):
        if tag == "li":
            self.path = None
