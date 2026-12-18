"""Parse mail HTML into a bounded node tree, stylesheet text and image sources."""
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

MAX_HTML = 8_000_000
MAX_DEPTH = 64
MAX_STACK = 256
MAX_NODES = 20_000
MAX_TEXT = 100_000
MAX_TOTAL_TEXT = 400_000
MAX_CSS = 200_000
MAX_URL = 8192
MAX_DATA_URL = 4_500_000
MAX_ATTR = 4096
MAX_IMAGES = 64

VOID = frozenset({
    "area", "base", "br", "col", "embed", "frame", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})

SKIP = frozenset({
    "script", "noscript", "template", "iframe", "frame", "frameset",
    "object", "embed", "applet", "svg", "math", "canvas", "audio", "video",
    "source", "track", "map", "area", "form", "input", "button", "select",
    "textarea", "option", "optgroup", "datalist", "output", "progress",
    "meter", "label", "fieldset", "legend", "title", "meta", "link", "base",
    "param", "xmp", "noembed", "noframes", "dialog",
})

ALLOWED = frozenset({
    "a", "abbr", "address", "article", "aside", "b", "big", "blockquote",
    "br", "caption", "center", "cite", "code", "col", "colgroup", "dd",
    "del", "div", "dl", "dt", "em", "figcaption", "figure", "font",
    "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "i",
    "img", "ins", "kbd", "li", "main", "mark", "nav", "ol", "p", "pre",
    "q", "s", "samp", "section", "small", "span", "strike", "strong",
    "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "time",
    "tr", "u", "ul", "var", "wbr",
})

_COMMON_ATTRS = frozenset({"class", "id", "style", "align", "valign", "dir"})
_EXTRA_ATTRS = {
    "a": frozenset({"href"}),
    "body": frozenset({"bgcolor"}),
    "td": frozenset({"width", "height", "bgcolor", "colspan", "rowspan", "nowrap"}),
    "th": frozenset({"width", "height", "bgcolor", "colspan", "rowspan", "nowrap"}),
    "tr": frozenset({"height", "bgcolor"}),
    "table": frozenset({"width", "height", "bgcolor", "border", "cellpadding", "cellspacing"}),
    "col": frozenset({"width", "span"}),
    "colgroup": frozenset({"width", "span"}),
    "font": frozenset({"color", "face", "size"}),
    "img": frozenset({"width", "height", "border"}),
    "hr": frozenset({"width", "size", "color", "noshade"}),
    "ol": frozenset({"start", "type"}),
    "li": frozenset({"value"}),
    "br": frozenset({"clear"}),
}

_STYLE_PROPS = frozenset({
    "color", "background", "background-color",
    "font", "font-family", "font-size", "font-weight", "font-style",
    "font-variant", "line-height", "letter-spacing", "word-spacing",
    "text-align", "text-decoration", "text-transform", "text-indent",
    "white-space", "word-break", "word-wrap", "overflow-wrap",
    "vertical-align",
    "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
    "padding", "padding-top", "padding-right", "padding-bottom", "padding-left",
    "border", "border-top", "border-right", "border-bottom", "border-left",
    "border-color", "border-style", "border-width", "border-radius",
    "border-top-left-radius", "border-top-right-radius",
    "border-bottom-left-radius", "border-bottom-right-radius",
    "border-collapse", "border-spacing", "box-sizing",
    "width", "height", "max-width", "min-width", "max-height", "min-height",
    "display", "overflow", "overflow-x", "overflow-y", "float", "clear",
    "table-layout", "empty-cells",
    "list-style", "list-style-type", "list-style-position",
})
_DISPLAY_VALUES = frozenset({
    "block", "inline", "inline-block", "table", "inline-table", "table-row",
    "table-row-group", "table-header-group", "table-footer-group",
    "table-cell", "table-column", "table-column-group", "list-item",
    "flex", "inline-flex", "contents",
})
_ALIGN = frozenset({"left", "center", "right", "justify"})
_VALIGN = frozenset({"top", "middle", "bottom", "baseline", "center"})
_DIR = frozenset({"ltr", "rtl", "auto"})

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_IMPORTANT = re.compile(r"\s*!\s*important\s*$", re.I)
_BAD_STYLE = re.compile(
    r"(?:url\s*\(|expression\s*\(|image-set|element\s*\(|attr\s*\(|var\s*\("
    r"|javascript|vbscript|behavior|binding|@|\\|<|>|\{|\}|/\*|\*/|[;:!])",
    re.I,
)
_HIDDEN_STYLE = re.compile(
    r"(?:^|;)\s*(?:"
    r"display\s*:\s*none\b"
    r"|visibility\s*:\s*hidden\b"
    r"|mso-hide\s*:\s*all\b"
    r"|opacity\s*:\s*0+(?:\.0+)?\s*(?:!\s*important\s*)?(?:;|$)"
    r"|max-height\s*:\s*0+(?:\.0+)?(?:px)?\s*(?:!\s*important\s*)?(?:;|$)"
    r")",
    re.I,
)
_BAD_URL = re.compile(r'[\s\x00-\x1f\x7f-\x9f\\<>"‪-‮⁦-⁩]')
_BAD_CID = re.compile(r'[\s\x00-\x1f\x7f-\x9f\\<>"\']')
_DATA_IMAGE = re.compile(
    r"data:image/(?:png|jpe?g|gif|webp|bmp);base64,([A-Za-z0-9+/=\s]*)", re.I
)
_TOKEN = re.compile(r"[A-Za-z0-9_-]+")
_DIM_ATTR = re.compile(r"\d{1,5}(?:\.\d{1,2})?(?:px|%)?", re.I)
_DIGITS = re.compile(r"\d{1,3}")
_COLOR = re.compile(
    r"(?:#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})"
    r"|[A-Za-z]{1,20})"
)
_FACE_BAD = re.compile(r"""[<>"'\\&;{}()]""")
_NUM_DIM = re.compile(r"\s*(\d+(?:\.\d+)?)\s*(?:px)?\s*", re.I)
_STYLE_DIM = re.compile(r"(?:^|;)\s*(?:width|height)\s*:\s*([^;]+)", re.I)


class _Full(Exception):
    pass


def _hidden(pairs):
    for name, value in pairs:
        name = name.lower()
        if name == "hidden":
            return True
        if name == "style" and value and _HIDDEN_STYLE.search(value):
            return True
        if name == "aria-hidden" and (value or "").strip().lower() == "true":
            return True
    return False


def _raw_attrs(pairs):
    raw = {}
    for name, value in pairs:
        raw[name.lower()] = "" if value is None else value
    return raw


def _safe_href(value):
    value = (value or "").strip()
    if not value or len(value) > MAX_URL or _BAD_URL.search(value):
        return ""
    try:
        url = urlsplit(value)
        if (url.scheme not in ("http", "https") or not url.hostname
                or url.username is not None or "%" in url.netloc or url.port == 0):
            return ""
    except ValueError:
        return ""
    return value


def _image_source(value):
    value = (value or "").strip()
    if not value:
        return None
    lower = value.lower()
    if lower.startswith("cid:"):
        rest = value[4:].strip()
        if not rest or len(value) > MAX_URL or _BAD_CID.search(rest):
            return None
        return value, False
    if lower.startswith("data:"):
        if len(value) > MAX_DATA_URL:
            return None
        match = _DATA_IMAGE.fullmatch(value)
        if not match or not re.search(r"[A-Za-z0-9+/=]", match.group(1)):
            return None
        return value, False
    if value.startswith("//"):
        value = "https:" + value
    if len(value) > MAX_URL or _BAD_URL.search(value):
        return None
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or "%" in url.netloc or url.port == 0):
            return None
    except ValueError:
        return None
    return value, True


def _is_pixel(raw):
    for key in ("width", "height"):
        match = _NUM_DIM.fullmatch(raw.get(key, ""))
        if match and float(match.group(1)) <= 2:
            return True
    for match in _STYLE_DIM.finditer(raw.get("style", "")):
        value = _IMPORTANT.sub("", match.group(1)).strip()
        number = _NUM_DIM.fullmatch(value)
        if number and float(number.group(1)) <= 2:
            return True
    return False


def _safe_style(value):
    if not value:
        return ""
    declarations = []
    length = 0
    for declaration in value.split(";"):
        if ":" not in declaration:
            continue
        prop, val = declaration.split(":", 1)
        prop = prop.strip().lower()
        if prop not in _STYLE_PROPS:
            continue
        val = _CONTROL.sub("", val).strip()
        val = _IMPORTANT.sub("", val).strip()
        if not val or len(val) > 300 or _BAD_STYLE.search(val):
            continue
        if prop == "background" and "(" in val:
            continue
        if prop == "display" and val.lower() not in _DISPLAY_VALUES:
            continue
        part = f"{prop}:{val}"
        if length + len(part) + 1 > MAX_ATTR:
            break
        declarations.append(part)
        length += len(part) + 1
    return ";".join(declarations)


def _safe_color(value):
    value = (value or "").strip()
    return value if _COLOR.fullmatch(value) else ""


def _safe_face(value):
    value = _CONTROL.sub("", value or "").strip()
    if not value or len(value) > 100 or _FACE_BAD.search(value):
        return ""
    return value


def _attrs_for(tag, pairs):
    raw = _raw_attrs(pairs)
    allowed = _COMMON_ATTRS | _EXTRA_ATTRS.get(tag, frozenset())
    result = {}
    for name, value in raw.items():
        if name not in allowed:
            continue
        if name == "class":
            tokens = [token for token in value.split() if _TOKEN.fullmatch(token)]
            if tokens:
                result["class"] = " ".join(tokens)[:1024]
        elif name == "id":
            value = value.strip()
            if _TOKEN.fullmatch(value) and len(value) <= 256:
                result["id"] = value
        elif name == "style":
            style = _safe_style(value)
            if style:
                result["style"] = style
        elif name == "href":
            href = _safe_href(value)
            if href:
                result["href"] = href
        elif name == "align":
            value = value.strip().lower()
            if value in _ALIGN:
                result["align"] = value
        elif name == "valign":
            value = value.strip().lower()
            if value in _VALIGN:
                result["valign"] = value
        elif name == "dir":
            value = value.strip().lower()
            if value in _DIR:
                result["dir"] = value
        elif name in ("width", "height"):
            value = value.strip()
            if _DIM_ATTR.fullmatch(value):
                result[name] = value
        elif name in ("bgcolor", "color"):
            color = _safe_color(value)
            if color:
                result[name] = color
        elif name in ("border", "cellpadding", "cellspacing"):
            value = value.strip()
            if _DIGITS.fullmatch(value):
                result[name] = value
        elif name in ("colspan", "rowspan", "span"):
            value = value.strip()
            if _DIGITS.fullmatch(value) and 0 < int(value) <= 200:
                result[name] = value
        elif name in ("nowrap", "noshade"):
            result[name] = ""
        elif name == "face":
            face = _safe_face(value)
            if face:
                result[name] = face
        elif name == "size":
            value = value.strip()
            if tag == "font":
                if re.fullmatch(r"[+-]?[1-7]", value):
                    result["size"] = value
            elif _DIGITS.fullmatch(value):
                result["size"] = value
        elif name in ("start", "value"):
            value = value.strip()
            if re.fullmatch(r"[+-]?\d{1,5}", value):
                result[name] = value
        elif name == "type":
            value = value.strip()
            if value in ("1", "a", "A", "i", "I"):
                result["type"] = value
        elif name == "clear":
            value = value.strip().lower()
            if value in ("left", "right", "both", "all", "none"):
                result["clear"] = value
    return result


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.nodes = []
        self.sources = []
        self.css_parts = []
        self.css_len = 0
        self.node_count = 0
        self.chars = 0

    def _children(self):
        if self.stack and self.stack[-1]["mode"] == "node":
            return self.stack[-1]["children"]
        return self.nodes

    def _push_skip(self, tag):
        if len(self.stack) < MAX_STACK:
            self.stack.append({"mode": "skip", "tag": tag})

    def _append_node(self, node):
        if self.node_count >= MAX_NODES:
            raise _Full
        self._children().append(node)
        self.node_count += 1

    def _add_text(self, data):
        data = _CONTROL.sub("", data)
        if not data:
            return
        if self.chars >= MAX_TOTAL_TEXT:
            raise _Full
        room = MAX_TOTAL_TEXT - self.chars
        truncated = len(data) > room
        if truncated:
            data = data[:room]
        children = self._children()
        if children and isinstance(children[-1], str):
            previous = children[-1]
            allowed = MAX_TEXT - len(previous)
            if len(data) > allowed:
                data = data[:allowed]
                truncated = True
            if data:
                children[-1] = previous + data
                self.chars += len(data)
        else:
            if len(data) > MAX_TEXT:
                data = data[:MAX_TEXT]
                truncated = True
            if not data:
                raise _Full
            if self.node_count >= MAX_NODES:
                raise _Full
            children.append(data)
            self.node_count += 1
            self.chars += len(data)
        if truncated:
            raise _Full

    def _add_css(self, data):
        data = _CONTROL.sub("", data)
        if not data or self.css_len >= MAX_CSS:
            return
        data = data[:MAX_CSS - self.css_len]
        self.css_parts.append(data)
        self.css_len += len(data)

    def _close_head(self):
        for i in range(len(self.stack) - 1, -1, -1):
            frame = self.stack[i]
            if frame["mode"] == "silent" and frame["tag"] == "head":
                del self.stack[i:]
                return

    def _start_style(self, pairs):
        if _hidden(pairs):
            self._push_skip("style")
            return
        type_value = ""
        for name, value in pairs:
            if name.lower() == "type" and value:
                type_value = value
        if type_value.strip().lower() not in ("", "text/css"):
            self._push_skip("style")
            return
        if self.css_parts and not self.css_parts[-1].endswith("\n"):
            self._add_css("\n")
        self.stack.append({"mode": "style", "tag": "style"})

    def _body(self, pairs):
        self._close_head()
        if _hidden(pairs):
            self._push_skip("body")
            return
        if self.stack:
            return
        attrs = _attrs_for("body", pairs)
        if attrs:
            node = {"tag": "div", "attrs": attrs, "children": []}
            self._append_node(node)
            self.stack.append({"mode": "node", "tag": "body", "children": node["children"], "depth": 1})

    def _handle_img(self, pairs):
        raw = _raw_attrs(pairs)
        if _is_pixel(raw) or len(self.sources) >= MAX_IMAGES:
            return
        resolved = _image_source(raw.get("src", ""))
        if not resolved:
            return
        if self.node_count >= MAX_NODES:
            raise _Full
        source, remote = resolved
        ref = len(self.sources)
        alt = _CONTROL.sub("", raw.get("alt", "")).strip()[:1000]
        attrs = {"ref": ref, "remote": remote, "alt": alt}
        attrs.update(_attrs_for("img", pairs))
        self.sources.append(source)
        self._append_node({"tag": "img", "attrs": attrs, "children": []})

    def _handle_normal(self, tag, pairs):
        parent_depth = 0
        if self.stack and self.stack[-1]["mode"] == "node":
            parent_depth = self.stack[-1]["depth"]
        depth = parent_depth + 1
        if depth > MAX_DEPTH:
            if tag not in VOID:
                self._push_skip(tag)
            return
        if self.node_count >= MAX_NODES:
            raise _Full
        node = {"tag": tag, "attrs": _attrs_for(tag, pairs), "children": []}
        self._append_node(node)
        if tag not in VOID:
            self.stack.append({
                "mode": "node", "tag": tag, "children": node["children"], "depth": depth
            })

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.stack:
            mode = self.stack[-1]["mode"]
            if mode == "skip":
                if tag not in VOID:
                    self._push_skip(tag)
                return
            if mode == "style":
                return
            if mode == "silent":
                if tag == "body":
                    self._body(attrs)
                    return
                if tag == "style" and self.stack[-1]["tag"] == "head":
                    self._start_style(attrs)
                elif tag in SKIP:
                    if tag not in VOID:
                        self._push_skip(tag)
                elif tag not in VOID:
                    self._push_silent(tag)
                return
        if tag == "html":
            if _hidden(attrs):
                self._push_skip("html")
            return
        if tag == "head":
            if _hidden(attrs):
                self._push_skip("head")
            else:
                self._push_silent("head")
            return
        if tag == "body":
            self._body(attrs)
            return
        if tag == "style":
            self._start_style(attrs)
            return
        if _hidden(attrs):
            if tag not in VOID:
                self._push_skip(tag)
            return
        if tag in SKIP:
            if tag not in VOID:
                self._push_skip(tag)
            return
        if tag == "img":
            self._handle_img(attrs)
            return
        if tag in VOID:
            if tag in ALLOWED:
                self._handle_normal(tag, attrs)
            return
        if tag not in ALLOWED:
            return
        self._handle_normal(tag, attrs)

    def _push_silent(self, tag):
        if len(self.stack) < MAX_STACK:
            self.stack.append({"mode": "silent", "tag": tag})

    def handle_endtag(self, tag):
        tag = tag.lower()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if self.stack:
            mode = self.stack[-1]["mode"]
            if mode == "style":
                self._add_css(data)
                return
            if mode in ("skip", "silent"):
                return
        self._add_text(data)


def parse_mail(html):
    if not isinstance(html, str):
        return [], "", []
    parser = _Parser()
    try:
        parser.feed(html[:MAX_HTML])
        parser.close()
    except (_Full, ValueError, AssertionError):
        pass
    return parser.nodes, "".join(parser.css_parts)[:MAX_CSS], parser.sources
