"""Extract a small, bounded text layout. No sender-supplied markup is rendered."""
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

MAX_BODY_CHARS = 100_000
MAX_LINK_CHARS = 8192
MAX_LINK_TOTAL = 256_000
MAX_RUNS = 4096
MAX_ATTACHMENTS = 64
MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024 * 1024
KINDS = {"p", "quote", "heading", "item", "pre"}


def valid_attachments(items):
    if not isinstance(items, list) or not 0 < len(items) <= MAX_ATTACHMENTS:
        return False
    for item in items:
        if (not isinstance(item, dict) or item.keys() != {"name", "type", "size"}
                or not isinstance(item["name"], str) or not 0 < len(item["name"]) <= 255
                or not isinstance(item["type"], str) or len(item["type"]) > 128
                or type(item["size"]) is not int or not 0 <= item["size"] <= MAX_ATTACHMENT_BYTES):
            return False
    return True


def web_link(value):
    if (not isinstance(value, str) or not 0 < len(value) <= MAX_LINK_CHARS
            or re.search(r'[\s\x00-\x1f\x7f\\<>"\u202a-\u202e\u2066-\u2069]', value)):
        return False
    try:
        url = urlsplit(value)
        return (url.scheme in ("http", "https") and bool(url.hostname)
                and url.username is None and "%" not in url.netloc and url.port != 0)
    except ValueError:
        return False


def valid_blocks(blocks):
    if not isinstance(blocks, list) or not 0 < len(blocks) <= MAX_RUNS:
        return False
    count = chars = links = 0
    for block in blocks:
        if (not isinstance(block, dict) or block.keys() != {"kind", "runs"}
                or not isinstance(block["kind"], str) or block["kind"] not in KINDS
                or not isinstance(block["runs"], list) or not block["runs"]):
            return False
        for run in block["runs"]:
            if (not isinstance(run, dict) or run.keys() - {"text", "href", "strong", "em"}
                    or not isinstance(run.get("text"), str)
                    or any(type(run.get(k, False)) is not bool for k in ("strong", "em"))
                    or ("href" in run and not web_link(run["href"]))):
                return False
            chars += len(run["text"])
            links += len(run.get("href", ""))
            count += 1
            if chars > MAX_BODY_CHARS or links > MAX_LINK_TOTAL or count > MAX_RUNS:
                return False
    return True


class _Full(Exception):
    pass


class _Reader(HTMLParser):
    SKIP = {"head", "script", "style", "noscript", "template", "title", "iframe", "object",
            "svg", "canvas", "textarea", "select", "button", "audio", "video"}
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
            "param", "source", "track", "wbr"}
    KINDS = {"blockquote": "quote", "pre": "pre", "li": "item",
             **{f"h{n}": "heading" for n in range(1, 7)}}
    BREAKS = {"p", "div", "br", "hr", "section", "article", "footer", "header", "table",
              "tr", "td", "th", "ul", "ol", "address", "figure", "figcaption", *KINDS}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.hidden = False
        self.kind = "p"
        self.style = {}
        self.blocks = []
        self.runs = []
        self.length = self.links = self.count = 0

    def flush(self):
        if self.kind != "pre" and self.runs:
            self.runs[-1]["text"] = self.runs[-1]["text"].rstrip()
            if not self.runs[-1]["text"]:
                self.runs.pop()
        if not self.runs:
            return
        runs, self.runs = self.runs, []
        if (len(runs) == 1 and "href" in runs[0] and self.blocks
                and self.blocks[-1]["runs"] == runs):
            return
        self.blocks.append({"kind": self.kind, "runs": runs})

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        style = (attrs.get("style") or "").lower()
        hidden = (self.hidden or tag in self.SKIP or "hidden" in attrs
                  or attrs.get("aria-hidden") == "true"
                  or re.search(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all)", style))
        if not hidden and tag in self.BREAKS:
            self.flush()
        if tag in self.VOID:
            if tag == "img" and not hidden and not any(
                    attrs.get(d) in ("0", "1", "0px", "1px") for d in ("width", "height")):
                alt = (attrs.get("alt") or attrs.get("title") or "").strip()
                if web_link(alt):
                    alt = ""
                if not alt and self.style.get("href"):
                    alt = urlsplit(self.style["href"]).hostname
                if alt:
                    self.handle_data(alt)
            return
        if len(self.stack) >= 128:
            raise _Full
        self.stack.append((tag, self.hidden, self.kind, self.style))
        self.hidden = bool(hidden)
        if self.hidden:
            return
        self.kind = self.KINDS.get(tag, self.kind)
        if tag in ("b", "strong"):
            self.style = dict(self.style, strong=True)
        elif tag in ("i", "em"):
            self.style = dict(self.style, em=True)
        elif tag == "a":
            href = (attrs.get("href") or "").strip()
            if web_link(href):
                self.style = dict(self.style, href=href)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                if not self.hidden and tag in self.BREAKS:
                    self.flush()
                _, self.hidden, self.kind, self.style = self.stack[i]
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.hidden:
            return
        if self.kind != "pre":
            data = re.sub(r"[\s\u200b\ufeff]+", " ", data)
            if not self.runs or self.runs[-1]["text"].endswith(" "):
                data = data.lstrip()
        if not data:
            return
        if self.count >= MAX_RUNS or self.length >= MAX_BODY_CHARS:
            raise _Full
        data = data[:MAX_BODY_CHARS - self.length]
        style = self.style
        href = style.get("href", "")
        if href and web_link(data.strip()) and len(data) > 80:
            data = urlsplit(href).hostname[:MAX_BODY_CHARS - self.length]
        if self.links + len(href) > MAX_LINK_TOTAL:
            style = {k: v for k, v in style.items() if k != "href"}
        self.runs.append(dict(style, text=data))
        self.links += len(style.get("href", ""))
        self.length += len(data)
        self.count += 1


def extract_html(html):
    parser = _Reader()
    try:
        parser.feed(html[:1_000_000])
        parser.close()
    except (_Full, ValueError, AssertionError):
        # A truncated or malformed tail must not discard the readable prefix.
        pass
    parser.flush()
    plain = "\n\n".join("".join(r["text"] for r in b["runs"]) for b in parser.blocks)
    return plain[:MAX_BODY_CHARS], parser.blocks


def contains_link(message, url):
    if not web_link(url):
        return False
    for block in message.get("bodyBlocks", []):
        if any(run.get("href") == url for run in block["runs"]):
            return True
    for match in re.finditer(r'https?://[^\s<>"]+', message.get("body", ""), re.I):
        bare = re.split("[，。！？、；：]", match[0], maxsplit=1)[0]
        if url in (match[0], bare.rstrip(".,;!")):
            return True
    return False
