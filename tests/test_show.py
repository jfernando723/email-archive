"""An email's page comes from a stranger. What of it reaches the browser?"""

import random
import re
import unittest
from html.parser import HTMLParser

from support import Test, mail, with_file, within

from archive import message, show

FETCHES = re.compile(r"(?i)@import|(?:url|src|image|image-set|cross-fade|element)\(\s*['\"]?\s*(?!/api/mail/1/part/|data:image/)[^'\"\s)]")
CAN_ACT = {"script", "iframe", "object", "embed", "applet", "form", "input", "button", "select", "textarea", "link", "meta", "base", "svg", "math", "template", "noscript",
           "frame", "frameset", "video", "audio", "source", "track", "portal", "marquee", "isindex", "keygen", "dialog", "slot", "plaintext", "xmp", "title", "html", "head", "body"}


class Look(HTMLParser):
    """Goes through a cleaned page the way a browser would, and notes what is in it."""

    def __init__(self, page):
        super().__init__()
        self.tags, self.sources, self.links, self.styles, self.wrong, self.text, self.in_style = [], [], [], [], [], "", False
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.in_style = tag == "style"
        if tag in CAN_ACT:
            self.wrong.append(tag)
        for name, value in attrs:
            if name.startswith("on") or name in ("srcdoc", "formaction", "action", "ping", "srcset", "data", "xlink:href", "http-equiv", "autofocus", "contenteditable", "background", "poster", "dynsrc", "lowsrc"):
                self.wrong.append(name)
            if name == "src":
                self.sources.append(value)
            elif name == "href":
                self.links.append(value)
            elif name == "style":
                self.styles.append(value)

    def handle_endtag(self, tag):
        self.in_style = False

    def handle_data(self, data):
        if self.in_style:
            self.styles.append(data)
        else:
            self.text += data


def as_read(css: str) -> str:
    """Style rules the way a browser takes them: numbers for letters, and no comments."""
    css = re.sub(r"\\([0-9a-fA-F]{1,6})\s?", lambda m: chr(min(int(m[1], 16), 0x10ffff)), css)
    return re.sub(r"/\*.*?(?:\*/|\Z)", "", re.sub(r"\\(.)", r"\1", css), flags=re.S)


def cleaned(source: str, pictures: bool = False, picture=lambda cid: f"/api/mail/1/part/{cid}/picture" if cid == "3" else "") -> Look:
    return Look(show.clean(source, picture, pictures)[0].decode())


class Safe(Test):
    def check(self, source: str, pictures: bool = False) -> Look:
        look = cleaned(source, pictures)
        self.assertEqual(look.wrong, [], source)
        for link in look.links:
            self.assertRegex(link, r"(?i)^(https?:|mailto:|tel:|ftp:|sms:|facetime:|geo:|webcal:|#)", source)
        for there in look.sources:
            self.assertRegex(there, r"(?i)^(/api/mail/1/part/|data:image/(png|jpe?g|gif|webp|bmp)[;,]" + ("|https?://" if pictures else "") + ")", source)
        for css in look.styles:
            css = as_read(css)
            for m in FETCHES.finditer(css):
                self.assertTrue(pictures and re.match(r"(?i)url\('https?://", css[m.start():]), f"{css!r} from {source!r}")
            self.assertNotRegex(css, r"(?i)expression\s*\(|behavior\s*:|-moz-binding\s*:|javascript:", source)
        return look

    TRICKS = """<script>alert(1)</script>
<SCRIPT SRC=http://x/x.js></SCRIPT>
<scr<script>ipt>alert(1)</scr</script>ipt>
<img src=x onerror=alert(1)>
<img src="javascript:alert(1)">
<img/src='x'/onerror='alert(1)'>
<img src=x:x onerror\x0c=alert(1)>
<a href="javascript:alert(1)">x</a>
<a href="JaVaScRiPt&colon;alert(1)">x</a>
<a href="java&#10;script:alert(1)">x</a>
<a href=" &#1; javascript:alert(1)">x</a>
<a href="\u00a0javascript:alert(1)">x</a>
<a href="data:text/html,<script>alert(1)</script>">x</a>
<a href="vbscript:x">x</a><a href="file:///etc/passwd">x</a><a href="//evil.example">x</a><a href="/api/imports">x</a><a href="blob:x">x</a>
<svg onload=alert(1)><animate onbegin=alert(1)></svg>
<svg><style><img src=x onerror=alert(1)></style></svg>
<math><mi xlink:href="data:x,<script>alert(1)</script>"></math>
<iframe src="javascript:alert(1)"></iframe><iframe srcdoc="<script>alert(1)</script>">
<form action="http://x"><input name=a><button formaction="javascript:x">x</button></form>
<meta http-equiv=refresh content="0;url=http://x"><base href="http://x/"><link rel=stylesheet href=http://x/x.css>
<body onload=alert(1) background="http://x/x.png">
<table background="http://x/x.png"><tr><td background="javascript:alert(1)">x</table>
<div style="background:url(http://x/x.png)">x</div>
<div style="background:url('http://x/x.png')">x</div>
<div style="background:url(&quot;http://x/x.png&quot;);width:expression(alert(1))">x</div>
<div style="behavior:url(x.htc);-moz-binding:url(http://x)">x</div>
<style>@import "http://x/x.css"; @import url(http://x/y.css); p{background:url(http://x/z.png)}</style>
<style></style><img src=x onerror=alert(1)></style>
<style><!--</style><img src=x onerror=alert(1)>--></style>
<style>a{}</sty</style>le><script>alert(1)</script>
<!--<img src="--><img src=x onerror=alert(1)//">
<!--><img src=x onerror=alert(1)>-->
<!-- --!><script>alert(1)</script> -->
<![CDATA[<script>alert(1)</script>]]>
<?xml version="1.0"?><script>alert(1)</script>
<noscript><p title="</noscript><img src=x onerror=alert(1)>"></noscript>
<title><img src=x onerror=alert(1)></title><textarea><script>alert(1)</script></textarea>
<xmp><script>alert(1)</script></xmp><plaintext><script>alert(1)</script>
<template><script>alert(1)</script></template>
<p title="&quot;><script>alert(1)</script>">x</p>
<p title='"><script>alert(1)</script>'>x</p>
<a title="x` onmouseover=alert(1)" href=http://x>x</a>
<img src="cid:3" srcset="http://x/x.png 2x" alt="ok">
<img src="//x.example/x.png"><img src="http://x/a.png"><img src="https://x/a.png" width=1 height=1>
<video poster=http://x src=http://x></video><audio src=http://x autoplay></audio><source src=http://x>
<object data="http://x"><param name=a><embed src=http://x></object>
<div/onclick=alert(1)>x</div/><details open ontoggle=alert(1)>x</details>
<a href="http://x" ping="http://evil" target=_top>x</a>
<area href="javascript:alert(1)"><map name=m><area href="https://ok.example"></map>
</div></body></html><script>alert(1)</script><p>after
<<script>alert(1);//<</script>
<a href=https://x"onclick=alert(1)//>x</a>
<img src="data:image/svg+xml,<svg onload=alert(1)>"><img src="data:text/html,x"><img src="data:image/png;base64,AAAA">
<img src='http://x/"onerror="alert(1)'>
<div style="background:url(http://x/&#41;;x:url(javascript:alert(1))">x</div>
<div style="background:u\\72l(http://x/x.png);background:\\75rl(http://x)">x</div>
<div style="background-image:image-set('http://x/x.png' 1x);content:'</style><script>alert(1)</script>'">x</div>
<div style="background:url(http://x/never-closed.png">x</div><div style="background:url('http://x/never-closed.png">x</div>
<div style="background:u/**/rl(http://x);x:/*;*/url(http://x)/*">x</div><div style="b:url(/*)*/http://x)">x</div>
<style>@im@import x;port "http://x/x.css";u<rl(http://x);u@import;rl(http://x)</style><style>@\\69mport 'http://x/x.css'</style>
<style>@font-face{font-family:x;src:url(http://x/x.woff)}p{background:src("http://x/x.png")}q{background:image("http://x/x.png")}</style>
<style/>p{background:url(http://x)}</style><script/>alert(1)</script><svg/onload=alert(1)>
<a href='http://x' title='never closed><script>alert(1)</script>
<img src=x title=">" onerror=alert(1)><img title='>' onerror=alert(1) src=http://x/">
<svg><svg></svg><script>alert(1)</script></svg><object><object></object><img src=x onerror=alert(1)>
<!-->x<!--->y<!-- z --!>w<!doctype html [<!entity x "y">]><script>alert(1)</script></ script><script >alert(1)</script\t\f x>""".split("\n")

    def test_tricks(self):
        for trick in self.TRICKS:
            for pictures in (False, True):
                self.check(trick, pictures)
        self.check("\n".join(self.TRICKS))

    def test_tricks_cut_up_and_joined_at_random(self):
        r = random.Random(11)
        for n in range(4000):
            pieces = r.choices(self.TRICKS, k=r.randint(1, 4))
            made = "".join(p[:r.randint(1, len(p))] if r.random() < .5 else p[r.randint(0, len(p) - 1):] for p in pieces)
            with self.subTest(n):
                self.check(made, r.random() < .5)

    def test_what_is_seen_stays(self):
        look = cleaned('<h1>Hi</h1><p>one <b>two</b></p><script>no</script><a href="https://x.example/a?b=1&amp;c=2">link</a><img src="cid:3" alt="p"><font color=red size=2>red</font>'
                       '<table width="600" cellpadding=0 bgcolor="#fff"><tr><td align=right valign=top colspan=2 style="padding:4px;color:#333">cell</td></tr></table>&amp; &lt;b&gt; &copy;')
        self.assertEqual(look.text, "Hione two" + "linkredcell& <b> ©")
        self.assertEqual((look.links, look.sources), (["https://x.example/a?b=1&c=2"], ["/api/mail/1/part/3/picture"]))
        self.assertIn("padding:4px;color:#333", look.styles)

    def test_pages_as_browsers_read_them(self):
        """What the HTML standard says about each of these, except where showing more does no harm."""
        for page, text in {"a<br/>b</br>c": "abc", "1 < 2 & 3 > 2 <3": "1 < 2 & 3 > 2 <3", "a<b": "a", "a<!-- b": "a b", "a<!-- b -->c": "ac", "a<!-->b": "ab", "a<!--->b": "ab", "a<!--b--!>c": "ac", "a<!b>c<?d>e</ f>g</>h": "acegh",
                           "a<![if !mso]>b<![endif]>c": "abc", "<!--[if mso]>a<![endif]-->b": "b", "<p title='a>b'>c": "c", "<p title=\"a>b\">c": "c", "<p title='a>c": "c", "<p title = a>c": "c", "<p =x>c": "c",
                           "<P>a</P >b</p x='>'>c": "abc", "a<x-y>b</x-y>c": "abc", "<title>a</title>b": "b", "<title>a<b></title>c": "c", "<svg><title>a</title><text>b</text></svg>c": "bc", "<svg/>a<svg><p>b</svg>c": "abc", "<video><source src=x>a</video>b": "ab", "a</": "a</", "a\0b": "ab",
                           "<script>a</script>b<script>c": "bc", "<style>a</style>b<style>c": "bc", "<noscript>a</noscript>b": "ab", "&lt;b&gt;&amp;amp;&nbsp;&copy 1": "<b>&amp;\xa0© 1", "<table><tr><td>a<td>b</table>": "ab"}.items():
            self.assertEqual(cleaned(page).text, text, page)

    def test_addresses_stay_as_they_were(self):
        for value, link in {"http://x/?a=1&copy=2&region=eu": "http://x/?a=1&copy=2&region=eu", "http://x/?a=1&amp;copy=2": "http://x/?a=1&copy=2", "http://x/&eacute;&eacute1;": "http://x/é&eacute1;", "http://x/&#38;&#x26;": "http://x/&&",
                            "http://x/?q=&quot;a b&quot;": 'http://x/?q="a b"', "  http://x/ ": "http://x/", "HTTP://X/": "HTTP://X/", "http://x/?a=&lt;b&gt;": "http://x/?a=<b>"}.items():
            self.assertEqual(cleaned(f'<a href="{value}">x</a>').links, [link], value)

    def test_style_rules_stay(self):
        css = "p>a{color:red}@media (max-width:600px){.x{width:100%!important}}.w-1\\/2{width:50%}q:before{content:'\\201C'}"
        self.assertEqual(cleaned(f"<style media=screen>{css}</style>x").styles, [css])
        self.assertEqual(show.clean("<style media=print>p{}</style>")[0], b'<style media="print">p{}</style>')
        self.assertEqual(show.clean("<style>@font-face{src:url(http://x)}@import url(http://x);p{}</style>"), (b"<style>  p{}</style>", False, False))

    def test_what_follows_a_tag_that_was_never_closed_is_shown(self):
        for tag in ("script", "title", "iframe", "svg", "object", "!--", "style"):
            self.assertIn("still here", cleaned(f"before<{tag}>x<p>still here</p>").text, tag)

    def test_internet_pictures(self):
        page = '<img src="https://x.example/a.png" width=600 height=100 alt="A &lt;view&gt;"><img src="https://x.example/dot.gif" width=1 height=1><img src=https://x.example/dot2.gif style="x" height="0">'
        made, left_out, _ = show.clean(page)
        self.assertTrue(left_out)
        self.assertNotIn(b"x.example", made)
        self.assertEqual(Look(made.decode()).text, "A <view>")
        made, left_out, _ = show.clean(page, pictures=True)
        self.assertFalse(left_out)
        self.assertEqual(Look(made.decode()).sources, ["https://x.example/a.png"])          # the dots are for watching, not for seeing
        self.assertFalse(show.clean('<img src="https://x.example/dot.gif" width=1 height=1>')[1])
        self.assertTrue(show.clean('<td background="https://x.example/a.png">')[1])
        self.assertFalse(show.clean('<img src="cid:gone">')[1])

    def test_tags_in_tags_in_tags(self):
        made, _, cut = show.clean("<b>" * 5000 + "deep" + "<p>x" * 5000 + "</b>" * 5000 + "after")
        self.assertEqual((made.count(b"<b>"), made.count(b"</b>"), made.count(b"<p>"), cut), (show.DEEPEST, show.DEEPEST, 5000, False))
        self.assertIn(b"deep", made)
        self.assertTrue(made.endswith(b"after"))

    def test_a_page_that_is_too_long(self):
        for made, _, cut in (show.clean("<p>some words</p>" * 100, most=300), show.plain("some words\n" * 100, 300)):
            self.assertTrue(cut)
            self.assertLess(len(made), 400)
        self.assertEqual(show.clean("<p>some words</p>")[2], False)
        before, show.MOST_SHOWN = show.MOST_SHOWN, 300
        try:
            for kind in ("text/plain", "text/html"):
                self.assertIn(show.TOO_LONG.encode(), show.page(message.Mail(mail(content_type=kind, text="<p>some words\n" * 100)), "/x"))
                self.assertNotIn(show.TOO_LONG.encode(), show.page(message.Mail(mail(content_type=kind)), "/x"))
        finally:
            show.MOST_SHOWN = before

    def test_it_does_not_take_long(self):
        many, tags = 200_000, ("script", "title", "svg", "object", "math", "iframe", "style")
        for what, page in {"beginnings": "<div>" * many, "ends": "</div>" * many, "other ends": "<div>" * many + "</p>" * many, "wrong order": "<b><i>" * many + "</b></i>" * many, "one tag of 2 MB": "<a " + "x=y " * 500_000 + ">",
                           "brackets": "<" * 500_000, "comments": "<!--" * many, "comments without a dash": "<!-- -" * many, "ands": "&" * 1_000_000, "numbers": "&#1" * many, "declarations": "<!x" * many, "marked": "<![x" * many, "ends without an end": "</x" * many,
                           "tags without an end": "<a x" * many, "quotes": "<a title='" * many, "two kinds of quotes": "<a title='\">" * many, "blanks": "<a" + " " * 2_000_000, "never closed": "".join(f"<{t}>" for t in tags) * 30_000,
                           "closed once": "".join(f"<{t}>" for t in tags) * 30_000 + "".join(f"</{t}>" for t in tags), "addresses": "<p style='" + "background:url(x);" * 50_000 + "'>", "addresses without an end": "<p style='" + "url(" * many + "'>",
                           "quoted ones": "<p style='" + 'url("' * many + "'>", "blanks in rules": "<style>" + "url(" + " " * many + "expression" + " " * many + "</style>", "rules": "<style>" + "@import" * many + "@font-face" * many + "/*" * many + "\\6" * many + "</style>"}.items():
            with self.subTest(what), within(2):
                show.clean(page)


class Whole(Test):
    def page(self, raw: bytes, **how) -> str:
        return show.page(message.Mail(message.as_kept(raw)), "/api/mail/1", **how).decode()

    def test_plain_text(self):
        made = self.page(mail(text="See http://x.example/a_b?c=1&d=2, or www.y.example.\n> <b>quoted</b>\n<script>x</script>\n"))
        look = Look(made[made.index("<body>") + 6:made.index("</body>")])
        self.assertEqual((look.links, look.wrong), (["http://x.example/a_b?c=1&d=2", "http://www.y.example"], []))
        self.assertIn("<script>x</script>", look.text)
        self.assertIn("> <b>quoted</b>", look.text)

    def test_subject_and_people_are_text(self):
        made = self.page(mail("</title><script>alert(1)</script>", **{"from": '"<img src=x onerror=alert(1)>" <a@b.example>'}), with_head=True)
        self.assertNotIn("<script", made)
        self.assertNotIn("<img", made)

    def test_pictures_in_the_email(self):
        raw = mail(content_type="multipart/related; boundary=b", text=b'--b\nContent-Type: text/html\n\n<img src="cid:a@x"><img src="cid:evil@x"><img src="cid:none@x" alt=missing>\n--b\nContent-Type: image/png\nContent-ID: <a@x>\n\nPNG\n'
                                                                      b"--b\nContent-Type: image/svg+xml\nContent-ID: <evil@x>\n\n<svg onload=alert(1)>\n--b--")
        look = Look(self.page(raw).split("<body>")[1])
        self.assertEqual(look.sources, ["/api/mail/1/part/1/picture"])

    def test_an_email_in_an_email(self):
        inner = mail("Inner", "deep words\n")
        made = self.page(mail("Outer", b"--o\n\ntop words\n--o\nContent-Type: message/rfc822\n\n" + inner + b"\n--o--", content_type="multipart/mixed; boundary=o"))
        self.assertLess(made.index("top words"), made.index("Inner"))
        self.assertLess(made.index("Inner"), made.index("deep words"))

    def test_the_time_is_the_readers(self):
        self.assertIn("Fri 07 Mar 2014 15:32", self.page(mail(), with_head=True, minutes=-60))

    def test_an_attached_page_is_not_shown(self):
        self.assertNotIn("evil", self.page(with_file("x", "page.html", "text/html", b"<p>evil</p>")))


if __name__ == "__main__":
    unittest.main()
