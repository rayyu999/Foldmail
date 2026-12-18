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
                and self.session.accounts.get(view.box.id) is view.box and view.mid in view.box.remote)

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
            if not box or mid not in box.remote:
                return {"rich": False}
            view = self.active = View(box, mid)
            source = box.reader_sources.get(mid)
        if source is None or source.get("partial") or source.get("htmlAttachment"):
            try:
                with self.session.provider(box) as profile:
                    with self.session.lock:
                        if not self.valid(view):
                            return {"rich": False}
                    updated = (providers.fetch_reader_source(profile, mid)
                               if source is None or source.get("partial") else source)
                    if updated and updated.get("htmlAttachment"):
                        raw = providers.gmail_attachment(profile, mid, updated["htmlAttachment"])
                        if raw:
                            updated = dict(updated, html=providers._decode_bytes(raw, updated.get("charset")))
                            del updated["htmlAttachment"]
                    if updated:
                        source = updated
                        with self.session.lock:
                            if self.valid(view):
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
            return dict(rich=True, view=view.token, autoImages=self.device.autoImages(), nodes=nodes, css=css)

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
                    view.graph = providers.graph_inline(profile, view.mid)
                return providers._b64url_decode(view.graph.get(cid))
            attachment = view.source.get("attachments", {}).get(cid)
            if profile["provider"] == "gmail" and "password" not in profile and attachment:
                return providers.gmail_attachment(profile, view.mid, attachment)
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
            if remote and (not self.device.readerVisible() or not (manual or self.device.autoImages())):
                return empty
        reason = ""
        try:
            if remote:
                raw, reason = mail_images.download(src, self.device)
            elif src[:4].lower() == "cid:":
                raw = self._inline(view, providers._content_id(unquote(src[4:])))
            else:
                raw = providers._b64url_decode(src.partition(",")[2])
            url = mail_images.image_data(raw)
        except Exception:
            url, reason = "", "network"
        with self.session.lock:
            if not self.valid(view) or (remote and (not self.device.readerVisible()
                                                   or not (manual or self.device.autoImages()))):
                return empty
            return {"dataUrl": url} if url else {"dataUrl": "", "reason": reason or "bitmap"}


class View:
    def __init__(self, box, mid):
        self.box = box
        self.mid = mid
        self.token = secrets.token_urlsafe(24)
        self.links = set()
        self.refs = []
        self.source = {}
        self.graph = None

    def matches(self, data):
        return data.get("accountId") == self.box.id and data.get("id") == self.mid
