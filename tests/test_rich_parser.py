"""Synthetic HTML safety and mail layout cases for the rich parser."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "android/app/src/main/python"))
from rich_parser import parse_mail


def walk(nodes):
    for node in nodes:
        if isinstance(node, dict):
            yield node
            yield from walk(node["children"])


def text(nodes):
    return "".join(
        node if isinstance(node, str) else text(node["children"]) for node in nodes
    )


def count_nodes(nodes):
    total = 0
    for node in nodes:
        total += 1
        if isinstance(node, dict):
            total += count_nodes(node["children"])
    return total


def depth(nodes):
    return max(
        [0] + [1 + depth(node["children"]) for node in nodes if isinstance(node, dict)]
    )


class RichParserTest(unittest.TestCase):
    def test_basic_structure_and_style(self):
        nodes, css, sources = parse_mail(
            '<p class="lead" id="intro" style="color:#333; font-size:16px">'
            "Hi <b>there</b></p>"
        )
        self.assertEqual(css, "")
        self.assertEqual(sources, [])
        self.assertEqual(len(nodes), 1)
        paragraph = nodes[0]
        self.assertEqual(paragraph["tag"], "p")
        self.assertEqual(paragraph["attrs"]["class"], "lead")
        self.assertEqual(paragraph["attrs"]["id"], "intro")
        self.assertIn("color:#333", paragraph["attrs"]["style"])
        self.assertIn("font-size:16px", paragraph["attrs"]["style"])
        self.assertEqual(text(nodes), "Hi there")
        self.assertEqual(paragraph["children"][0], "Hi ")
        self.assertEqual(paragraph["children"][1]["tag"], "b")

    def test_full_document_and_head_style(self):
        html = (
            "<!DOCTYPE html><html><head><title>Secret title</title>"
            "<meta charset='utf-8'><style>.btn{color:red}</style></head>"
            "<body bgcolor='#fff'><div>Hello</div></body></html>"
        )
        nodes, css, sources = parse_mail(html)
        self.assertEqual(css, ".btn{color:red}")
        self.assertEqual(sources, [])
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0]["tag"], "div")
        self.assertEqual(text(nodes), "Hello")

    def test_body_style_is_carried_by_a_safe_wrapper(self):
        nodes, _, _ = parse_mail(
            '<body bgcolor="#f8f4ef" style="color:#234567;font:16px Arial;background-image:url(https://x)" '
            'class="receipt" onload="bad()"><p>Invoice</p></body>'
        )
        self.assertEqual(nodes[0]["tag"], "div")
        self.assertEqual(nodes[0]["attrs"], {"bgcolor": "#f8f4ef", "class": "receipt",
                                            "style": "color:#234567;font:16px Arial"})
        self.assertEqual(text(nodes), "Invoice")

    def test_implicit_head_close_at_body(self):
        nodes, css, _ = parse_mail(
            "<html><head><style>.a{color:blue}</style><body><p>Hi</p>"
        )
        self.assertEqual(css, ".a{color:blue}")
        self.assertEqual(text(nodes), "Hi")
        self.assertEqual(nodes[0]["tag"], "p")

    def test_marketing_table_button_and_font_preserved(self):
        html = (
            '<table role="presentation" width="600" cellpadding="0" cellspacing="0" '
            'border="0" align="center" bgcolor="#f4f4f4">'
            '<tr><td width="100%" valign="top" style="padding:24px;background-color:#fff">'
            '<h1 style="font-size:24px;line-height:1.2;margin:0 0 12px">Hello</h1>'
            '<p style="margin:0"><a class="btn" href="https://example.com/offer?a=1&amp;b=2" '
            'style="display:inline-block;padding:12px 20px;background-color:#0055ff;'
            'color:#fff;text-decoration:none">Buy</a></p>'
            '<font color="#333333" face="Arial" size="3">Note</font>'
            "</td></tr></table>"
        )
        nodes, css, sources = parse_mail(html)
        self.assertEqual(css, "")
        self.assertEqual(sources, [])
        found = {node["tag"]: node for node in walk(nodes)}
        table = nodes[0]
        self.assertEqual(table["tag"], "table")
        self.assertEqual(table["attrs"]["width"], "600")
        self.assertEqual(table["attrs"]["cellpadding"], "0")
        self.assertEqual(table["attrs"]["cellspacing"], "0")
        self.assertEqual(table["attrs"]["border"], "0")
        self.assertEqual(table["attrs"]["align"], "center")
        self.assertEqual(table["attrs"]["bgcolor"], "#f4f4f4")
        self.assertNotIn("role", table["attrs"])
        cell = found["td"]
        self.assertEqual(cell["attrs"]["width"], "100%")
        self.assertEqual(cell["attrs"]["valign"], "top")
        self.assertEqual(cell["attrs"]["style"], "padding:24px;background-color:#fff")
        heading = found["h1"]
        self.assertEqual(
            heading["attrs"]["style"],
            "font-size:24px;line-height:1.2;margin:0 0 12px",
        )
        anchor = found["a"]
        self.assertEqual(anchor["attrs"]["class"], "btn")
        self.assertEqual(
            anchor["attrs"]["href"], "https://example.com/offer?a=1&b=2"
        )
        self.assertIn("display:inline-block", anchor["attrs"]["style"])
        self.assertIn("background-color:#0055ff", anchor["attrs"]["style"])
        font = found["font"]
        self.assertEqual(font["attrs"]["color"], "#333333")
        self.assertEqual(font["attrs"]["face"], "Arial")
        self.assertEqual(font["attrs"]["size"], "3")
        body_text = text(nodes)
        for word in ("Hello", "Buy", "Note"):
            self.assertIn(word, body_text)

    def test_links_filtered(self):
        nodes, _, _ = parse_mail(
            '<a href="https://ok.example/path">ok</a>'
            '<a href="http://ok.example">http</a>'
            '<a href="javascript:alert(1)" onclick="x()" target="_blank">bad</a>'
            '<a href="java&#x73;cript:alert(1)">encoded</a>'
            '<a href="data:text/html,hi">data</a>'
            '<a href="//cdn.example/x">relative</a>'
        )
        anchors = [node for node in walk(nodes) if node["tag"] == "a"]
        self.assertEqual(len(anchors), 6)
        self.assertEqual(
            [anchor["attrs"].get("href") for anchor in anchors],
            ["https://ok.example/path", "http://ok.example", None, None, None, None],
        )
        for anchor in anchors[2:]:
            self.assertNotIn("onclick", anchor["attrs"])
            self.assertNotIn("target", anchor["attrs"])

    def test_images_and_sources(self):
        html = (
            '<img src="https://img.example/a.png" alt="A" width="600" height="400" '
            'style="display:block;width:100%" class="hero">'
            '<img src="//cdn.example/b.jpg" alt="">'
            '<img src="cid:logo123@example" alt="Logo">'
            '<img src="data:image/png;base64,iVBORw0KGgo=" alt="dot">'
            '<img src="http://insecure.example/c.png" alt="http">'
            '<img src="data:image/svg+xml;base64,PHN2Zz4=" alt="svg">'
            '<img src="https://img.example/d.png" width="1" height="1" alt="pixel">'
            '<img src="https://img.example/e.png" style="width:0;height:0" alt="zero">'
            '<img src="https://img.example/f.png" style="display:none" alt="hidden">'
            '<img src="javascript:alert(1)" alt="js">'
        )
        nodes, css, sources = parse_mail(html)
        self.assertEqual(css, "")
        images = [node for node in walk(nodes) if node["tag"] == "img"]
        self.assertEqual(len(images), 4)
        self.assertEqual(
            sources,
            [
                "https://img.example/a.png",
                "https://cdn.example/b.jpg",
                "cid:logo123@example",
                "data:image/png;base64,iVBORw0KGgo=",
            ],
        )
        self.assertEqual([image["attrs"]["ref"] for image in images], [0, 1, 2, 3])
        self.assertEqual(
            [image["attrs"]["remote"] for image in images],
            [True, True, False, False],
        )
        self.assertEqual(
            [image["attrs"]["alt"] for image in images], ["A", "", "Logo", "dot"]
        )
        for image in images:
            self.assertNotIn("src", image["attrs"])
        first = images[0]["attrs"]
        self.assertEqual(first["width"], "600")
        self.assertEqual(first["height"], "400")
        self.assertEqual(first["class"], "hero")
        self.assertIn("display:block", first["style"])
        self.assertIn("width:100%", first["style"])

    def test_image_limit_is_64(self):
        html = "".join(
            f'<img src="https://img.example/{i}.png" alt="{i}">' for i in range(70)
        )
        nodes, _, sources = parse_mail(html)
        self.assertEqual(len(sources), 64)
        images = [node for node in walk(nodes) if node["tag"] == "img"]
        self.assertEqual(len(images), 64)
        self.assertEqual([image["attrs"]["ref"] for image in images], list(range(64)))

    def test_data_image_rules(self):
        good = [
            "data:image/jpeg;base64,/9j/4AAQ",
            "data:image/gif;base64,R0lGOD",
            "data:image/webp;base64,UklG",
            "data:image/bmp;base64,Qk0=",
        ]
        bad = [
            "data:image/svg+xml;base64,PHN2Zz4=",
            "data:text/html;base64,PGh0bWw+",
            "data:image/png,abc",
            "data:image/png;base64,",
        ]
        html = "".join(f'<img src="{src}" alt="">' for src in good + bad)
        nodes, _, sources = parse_mail(html)
        self.assertEqual(sources, good)
        images = [node for node in walk(nodes) if node["tag"] == "img"]
        self.assertEqual(len(images), 4)
        self.assertTrue(all(image["attrs"]["remote"] is False for image in images))

    def test_hidden_content_removed(self):
        html = (
            '<div style="display:none">secret1</div>'
            '<div style="visibility: hidden">secret2</div>'
            '<div style="mso-hide:all">secret3</div>'
            '<div style="max-height:0;overflow:hidden">secret4</div>'
            '<div hidden>secret5</div>'
            '<div aria-hidden="true">secret6</div>'
            '<span style="display:none"><a href="https://x.example">secret7</a></span>'
            '<p style="color:#333">visible</p>'
        )
        nodes, _, _ = parse_mail(html)
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0]["tag"], "p")
        self.assertEqual(text(nodes), "visible")

    def test_duplicate_hidden_style_removed(self):
        nodes, _, _ = parse_mail(
            '<div style="color:red" style="display:none">secret</div><p>ok</p>'
        )
        self.assertEqual(text(nodes), "ok")
        self.assertEqual(len(nodes), 1)

    def test_scripts_svg_forms_and_metadata_removed(self):
        html = (
            "<script>window.evil=1</script>"
            "<style>@media (max-width:600px){.x{display:block}}</style>"
            '<svg><a href="https://x.example"><circle/></a>'
            "<script>alert(1)</script><style>.svg{}</style></svg>"
            "<math><mtext>math</mtext></math>"
            '<form action="https://evil.example"><input name="q" value="v">'
            "<button>Send</button><label>Label</label></form>"
            '<iframe src="https://evil.example">frame</iframe>'
            '<object data="x"><param name="a" value="b">obj</object>'
            '<meta http-equiv="refresh" content="0;url=https://evil.example">'
            '<link rel="stylesheet" href="https://evil.example/a.css">'
            "<noscript>noscript</noscript>"
            "<template><p>template</p></template>"
            "<!-- comment <p>hidden</p> -->"
            '<p onclick="alert(1)">Safe</p>'
        )
        nodes, css, sources = parse_mail(html)
        self.assertEqual(len(nodes), 1)
        self.assertEqual(text(nodes), "Safe")
        self.assertNotIn("alert", repr(nodes))
        self.assertNotIn("evil", repr(nodes))
        self.assertIn("@media", css)
        self.assertNotIn("window.evil", css)
        self.assertNotIn(".svg", css)
        self.assertEqual(sources, [])

    def test_inline_style_keeps_only_safe_properties(self):
        html = (
            '<p style="color: #336699; font-family: Arial, sans-serif; font-size: 14px; '
            "background-image: url(https://evil.example/pixel); "
            "background: url(https://evil.example/x); position: fixed; "
            'expression: alert(1); width: 100px !important">Text</p>'
            '<p style="font-weight:bold; color:red; mso-hide:all">Hidden</p>'
        )
        nodes, _, _ = parse_mail(html)
        self.assertEqual(len(nodes), 1)
        style = nodes[0]["attrs"]["style"]
        self.assertIn("color:#336699", style)
        self.assertIn("font-family:Arial, sans-serif", style)
        self.assertIn("font-size:14px", style)
        self.assertIn("width:100px", style)
        for bad in ("url", "background-image", "position", "expression", "important"):
            self.assertNotIn(bad, style)
        self.assertEqual(text(nodes), "Text")

    def test_attribute_value_sanitizing(self):
        html = (
            '<table background="https://evil.example/x.png" onclick="x()" '
            'style="border-collapse:collapse" bgcolor="url(javascript:1)" '
            'width="1234567">'
            '<tr><td colspan="2" rowspan="0" nowrap align="middle" valign="center" '
            'bgcolor="white" style="background:url(https://evil.example);padding:8px">'
            "x</td></tr></table>"
        )
        nodes, _, _ = parse_mail(html)
        table = nodes[0]
        self.assertEqual(table["tag"], "table")
        self.assertNotIn("background", table["attrs"])
        self.assertNotIn("onclick", table["attrs"])
        self.assertNotIn("width", table["attrs"])
        self.assertNotIn("bgcolor", table["attrs"])
        self.assertEqual(table["attrs"]["style"], "border-collapse:collapse")
        cell = table["children"][0]["children"][0]
        self.assertEqual(cell["attrs"]["colspan"], "2")
        self.assertNotIn("rowspan", cell["attrs"])
        self.assertIn("nowrap", cell["attrs"])
        self.assertNotIn("align", cell["attrs"])
        self.assertEqual(cell["attrs"]["valign"], "center")
        self.assertEqual(cell["attrs"]["bgcolor"], "white")
        self.assertEqual(cell["attrs"]["style"], "padding:8px")

    def test_style_tags_collected(self):
        html = (
            "<style>.a{color:red}</style><p>x</p>"
            '<style type="text/css">@media(max-width:600px){.b{display:block}}</style>'
            '<style type="text/plain">bad</style>'
        )
        nodes, css, _ = parse_mail(html)
        self.assertEqual(text(nodes), "x")
        self.assertEqual(
            css,
            ".a{color:red}\n@media(max-width:600px){.b{display:block}}",
        )

    def test_malformed_html_and_entities(self):
        nodes, _, _ = parse_mail(
            "<p>Tom &amp; Jerry &lt;3</p><div><span>unclosed</p><b>bold"
        )
        self.assertEqual(text(nodes), "Tom & Jerry <3unclosedbold")
        self.assertEqual([node["tag"] for node in nodes], ["p", "div"])
        self.assertIn("b", [node["tag"] for node in walk(nodes)])

    def test_void_and_self_closing_tags(self):
        nodes, _, sources = parse_mail(
            '<p>a<br/>b<hr width="50%"><img src="https://x.example/i.png" /></p>'
        )
        self.assertEqual(sources, ["https://x.example/i.png"])
        self.assertEqual(text(nodes), "ab")
        paragraph = nodes[0]
        child_tags = [
            child["tag"] for child in paragraph["children"] if isinstance(child, dict)
        ]
        self.assertEqual(child_tags, ["br", "hr", "img"])

    def test_tree_depth_node_text_and_css_limits(self):
        deep = "<div>" * 200 + "deep" + "</div>" * 200
        nodes, _, _ = parse_mail(deep)
        self.assertLessEqual(depth(nodes), 64)
        self.assertEqual(text(nodes), "")

        nodes, _, _ = parse_mail("<span>x</span>" * 20000)
        self.assertLessEqual(count_nodes(nodes), 20000)
        self.assertGreater(count_nodes(nodes), 0)

        nodes, _, _ = parse_mail("<p>" + "a" * 300_000 + "</p>")
        self.assertLessEqual(len(text(nodes)), 100_000)
        self.assertGreater(len(text(nodes)), 0)

        css_html = (
            "<style>" + "a{color:red}" * 30000 + "</style><p>ok</p>"
        )
        nodes, css, _ = parse_mail(css_html)
        self.assertLessEqual(len(css), 200_000)
        self.assertEqual(text(nodes), "ok")


if __name__ == "__main__":
    unittest.main()
