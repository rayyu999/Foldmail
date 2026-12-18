"""Installed desktop app fixtures. Only the pinned project JPEG uses the network."""
from pathlib import Path

SAMPLE = ("https://raw.githubusercontent.com/rayyu999/Foldmail/"
          "1f0a0fb19c93b41b4e17cb56d6124b392936d461/public/assets/chen.jpg")
PNG = ("iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAIAAABvFaqvAAAAH0lEQVR4nGNQbrxLFcQwatCoQaMGjRo0atCoQQNvEABE"
       "9WJut8E4qgAAAABJRU5ErkJggg==")
HTML = ('<style>.headline { color: #14532d; }</style><h2 class="headline">图文来信</h2>'
        '<img width="24" height="24" alt="内嵌" src="cid:logo">'
        f'<img width="108" height="108" alt="公开样图" src="{SAMPLE}">'
        '<img width="1" height="1" src="https://tracker.invalid/pixel">'
        '<table width="100%"><tr><th>Status</th><th width="100%">Job</th><th>Annotations</th></tr>'
        '<tr><td>!</td><td>Package / mobile</td><td nowrap>3 notes</td></tr></table>')


def capture(profile, mid):
    if "_reader_sources" in profile:
        profile["_reader_sources"][mid] = {"html": HTML, "inline": {"logo": PNG}}


def script():
    return Path(__file__).with_name("desktop_letter.js").read_text(encoding="utf-8")
