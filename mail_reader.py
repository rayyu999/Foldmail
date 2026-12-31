"""One foreground reading session. Never accept a resource URL from the WebView."""
import secrets
from urllib.parse import unquote

import app
import mail_images
import providers
from mail_content import web_link
from rich_parser import parse_mail


def _links(nodes):
    for node in nodes:
        if isinstance(node, dict):
            href = node["attrs"].get("href")
            if node["tag"] == "a" and web_link(href):
                yield href
            yield from _links(node["children"])


class Reader:
    def __init__(self, service, device):
        self.session = service.session
        self.device = device
        self.active = None

    def valid(self, view):
        return (view is self.active and not self.session.closed.is_set()
                and self.session.accounts.get(view.box.id) is view.box and view.box.has_remote(view.mid))

    def close(self, token=None):
        with self.session.lock:
            if not token or (self.active and self.active.token == token):
                self.active = None

    def open(self, data):
        key, mid = app.text(data, "accountId", 128), app.text(data, "id", 2048)
        self.session.load()
        with self.session.lock:
            self.active = None
            box = self.session.accounts.get(key)
            found = box.find_remote(mid) if box else None
            if not found:
                return {"rich": False}
            folder, raw_id, _ = found
            view = self.active = View(box, mid, folder=folder, raw_id=raw_id)
            source = box.reader_sources.get(mid)
        if source is None or source.get("partial") or source.get("htmlAttachment"):
            try:
                with self.session.provider(box) as profile:
                    with self.session.lock:
                        if not self.valid(view):
                            return {"rich": False}
                    if source is None or source.get("partial"):
                        updated = (providers.fetch_reader_source(profile, raw_id)
                                   if folder == "inbox"
                                   else providers.fetch_reader_source(profile, raw_id, folder=folder))
                    else:
                        updated = source
                    if updated and updated.get("htmlAttachment"):
                        raw = providers.gmail_attachment(profile, raw_id, updated["htmlAttachment"])
                        if raw:
                            updated = dict(updated, html=providers._decode_bytes(raw, updated.get("charset")))
                            del updated["htmlAttachment"]
                    if updated:
                        source = updated
                        with self.session.lock:
                            if self.valid(view):
                                meta = updated.get("attachmentsMeta")
                                if app.valid_attachments(meta):
                                    found_now = box.find_remote(mid)
                                    if found_now is not None:
                                        found_now[2]["attachments"] = meta
                                box.cache_reader(mid, source)
                                self.session.persist(box)
            except Exception:
                # An offline upgrade may still have a readable, partial IMAP body.
                pass
        if not source or not source.get("html"):
            self.close(view.token)
            return {"rich": False}
        nodes, css, refs = parse_mail(source["html"])
        if not nodes:
            self.close(view.token)
            return {"rich": False}
        view.links = set(_links(nodes))
        view.refs = refs
        view.source = source
        with self.session.lock:
            if not self.valid(view):
                return {"rich": False}
            auto_images = False if folder == "spam" else self.device.autoImages()
            return dict(rich=True, view=view.token, autoImages=auto_images, nodes=nodes, css=css)

    def allows_link(self, data):
        with self.session.lock:
            view = self.active
            return (view and self.valid(view) and view.matches(data)
                    and web_link(data.get("url")) and data["url"] in view.links)

    def _inline(self, view, cid):
        encoded = view.source.get("inline", {}).get(cid)
        if encoded:
            return providers._b64url_decode(encoded)
        with self.session.provider(view.box) as profile:
            with self.session.lock:
                if not self.valid(view):
                    return b""
            if profile["provider"] == "outlook":
                if view.graph is None:
                    view.graph = providers.graph_inline(profile, view.raw_id)
                return providers._b64url_decode(view.graph.get(cid))
            attachment = view.source.get("attachments", {}).get(cid)
            if profile["provider"] == "gmail" and "password" not in profile and attachment:
                return providers.gmail_attachment(profile, view.raw_id, attachment)
        return b""

    def image(self, data):
        app.require(data.keys() == {"accountId", "id", "view", "ref", "manual"})
        ref, manual = data["ref"], data["manual"]
        app.require(type(ref) is int and type(manual) is bool)
        empty = {"dataUrl": ""}
        with self.session.lock:
            view = self.active
            if (not view or not self.valid(view) or not view.matches(data) or data["view"] != view.token
                    or not 0 <= ref < len(view.refs)):
                return empty
            src = view.refs[ref]
            remote = src[:6].lower() == "https:"

        def allowed():
            with self.session.lock:
                allow_auto = view.folder != "spam" and self.device.autoImages()
                return self.valid(view) and (not remote or
                                             (self.device.readerVisible() and (manual or allow_auto)))

        if not allowed():
            return empty
        reason = ""
        try:
            if remote:
                raw, reason = mail_images.download(src, self.device, allowed=allowed)
            elif src[:4].lower() == "cid:":
                raw = self._inline(view, providers._content_id(unquote(src[4:])))
            else:
                raw = providers._b64url_decode(src.partition(",")[2])
            url = mail_images.image_data(raw)
        except Exception:
            url, reason = "", "network"
        if not allowed():
            return empty
        return {"dataUrl": url} if url else {"dataUrl": "", "reason": reason or "bitmap"}


class View:
    def __init__(self, box, mid, *, folder="inbox", raw_id=None):
        self.box = box
        self.mid = mid
        self.folder = folder
        self.raw_id = raw_id or mid
        self.token = secrets.token_urlsafe(24)
        self.links = set()
        self.refs = []
        self.source = {}
        self.graph = None

    def matches(self, data):
        return data.get("accountId") == self.box.id and data.get("id") == self.mid
