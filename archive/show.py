"""An email as a page of its own, made safe to show.

An email is written by a stranger, and its page is shown inside the archive's own. Three walls
stand in between, and each would do alone:

  1. Here, everything that is not on a list of harmless things is taken out.
  2. The answer carries POLICY, which forbids the browser scripts, forms and the internet.
  3. The archive's page shows it in a frame that may not run scripts (page/app.js).
"""

from __future__ import annotations

import html
import re
import time
import urllib.parse
from html.entities import html5

from . import message

_FRAME = "sandbox allow-same-origin allow-popups allow-popups-to-escape-sandbox; default-src 'none'; style-src 'unsafe-inline'; " \
         "form-action 'none'; base-uri 'none'; frame-ancestors 'self'; "
POLICY = _FRAME + "img-src 'self' data:"
POLICY_WITH_PICTURES = _FRAME + "img-src 'self' data: https: http:"

_KEPT = frozenset("""a abbr address area article aside b bdi bdo big blockquote br caption center cite code col colgroup dd del details dfn
    div dl dt em figcaption figure font footer h1 h2 h3 h4 h5 h6 header hr i img ins kbd li main map mark nav ol p pre q s samp section
    small span strike strong sub summary sup table tbody td tfoot th thead time tr tt u ul var wbr""".split())
_GONE = frozenset("script title iframe".split())                     # with everything in them. Of all others only the tag goes
_VOID = frozenset("area br col hr img wbr".split())
_ENDS_BY_ITSELF = frozenset("p li dt dd tr td th tbody thead tfoot colgroup".split())
_ATTRIBUTES = frozenset("""align alt bgcolor border cellpadding cellspacing cite class clear color cols colspan compact coords dir face
    headers height hspace id lang media noshade nowrap open reversed rowspan rules scope shape size span start summary title type usemap
    valign value vspace width""".split())
_SAFE_LINK = re.compile(r"(?:https?|mailto|tel|ftp|sms|facetime|geo|webcal):", re.I)
_PICTURE_DATA = re.compile(r"data:image/(?:png|jpe?g|gif|webp|bmp)[;,]", re.I)
_SIZE = re.compile(r"\s*(\d{1,4}(?:\.\d+)?)(%?)")
_BLANKS = re.compile(r"[\x00-\x20\x7f-\xa0\u200b-\u200f\u2028-\u202f\ufeff]+")

# How a page is read. The + after a + or * stands for "never go back", so that no page takes longer than its length allows.
_TEXT = re.compile(r"(?:[^<]++|<(?![a-zA-Z!?]|/[\s\S]))++")
_TAG = re.compile(r"[a-zA-Z][^\t\n\f\r />]*+")
_ATTRIBUTE = re.compile(r"[\t\n\f\r /]*+(?:(>)|([^\t\n\f\r />][^\t\n\f\r />=]*+)"
                        r"(?:[\t\n\f\r ]*+=[\t\n\f\r ]*+(?:\"([^\"]*+)\"|'([^']*+)'|([^\t\n\f\r >]*+)))?+)")
_COMMENT = re.compile(r"-?>|.*?--!?>", re.S)
_END = {name: re.compile(rf"</{name}(?=[\t\n\f\r />])", re.I) for name in _GONE | {"style"}}      # in these a "<" means nothing else
_REFERENCE = re.compile(r"&(?:#(?:[0-9]++|[xX][0-9a-fA-F]++);?|([a-zA-Z][a-zA-Z0-9]*+)(;?))")

_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})(?:\r\n|[ \t\r\n\f])?|([g-zG-Z-]))")
_CSS_COMMENT = re.compile(r"/\*.*?(?:\*/|\Z)", re.S)
_CSS_BAD = re.compile(r"@import[^;]*+;?|@font-face[^}]*+}?|(?:expression|image-set|(?<![\w-])(?:image|src|element))\s*+\(|"
                      r"(?:behavior|-moz-binding|javascript)\s*+:", re.I)
_CSS_URL = re.compile(r"url\(\s*+(?:\"([^\"]*+)\"|'([^']*+)'|([^)]*+))\s*+\)?", re.I)


MOST_SHOWN = 20_000_000                                              # bytes of an email's page
TOO_LONG = "This email is too long to be shown whole. “Save email” gives you all of it."
DEEPEST = 1000                                                       # tags in tags; browsers do not follow any further either
MOST_ATTRIBUTES = 200                                                # of one tag


class _Written(bytearray):
    """A page while it is being written. As bytes: in a text of Python, one odd letter makes all others four times as large."""

    def write(self, text: str) -> None:
        self += text.encode("utf-8", "replace")


class _Cleaner:
    """Reads a page as browsers do, and writes it again from what is allowed in it."""

    def __init__(self, page: str, picture, pictures: bool, most: int):
        self.page, self.picture, self.pictures, self.most = page.replace("\0", ""), picture, pictures, most
        self.left_out = False                                        # whether a picture on the internet was
        self.cut = False                                             # whether there was more than `most` bytes
        self.out = _Written()
        self.open: dict[str, list[int]] = {}                         # by name, when the ones not closed yet began
        self.begun = self.deep = 0

    def read(self) -> bytearray:
        page, at, comments = self.page, 0, True
        ends = dict(_END)
        while at < len(page):
            if len(self.out) >= self.most:
                self.cut = True
                break
            m = _TEXT.match(page, at)
            if m:
                self.out.write(html.escape(message.unescape(m[0]), quote=False))
                at = m.end()
                continue
            closing = page[at + 1] == "/"
            m = _TAG.match(page, at + 1 + closing)
            if not m:                                                # a comment, or something browsers do not know either
                m = _COMMENT.match(page, at + 4) if comments and page.startswith("<!--", at) else None
                if m:
                    at = m.end()
                elif page.startswith("<!--", at):                    # never closed: better show what comes after it
                    at, comments = at + 4, False
                else:
                    at = page.find(">", at) + 1 or len(page)
                continue
            tag, attributes, at = m[0].lower(), [], m.end()
            while m := _ATTRIBUTE.match(page, at):
                at = m.end()
                if m[1]:
                    break
                if len(attributes) < MOST_ATTRIBUTES:
                    attributes.append((m[2].lower(), _value(m[3] or m[4] or m[5] or "")))
            else:
                break                                                # cut off in the middle of a tag
            if closing:
                self._close(tag)
            elif tag in ends:
                m = ends[tag].search(page, at)
                if not m:                                            # never closed: this too
                    del ends[tag]
                    continue
                if tag == "style":
                    self.out.write(f"<style{self._attributes(tag, attributes)}>{self._css(page[at:m.start()].replace('<', ' '))}</style>")
                at = m.start()
            elif tag == "body" or tag in _KEPT:
                self._begin(tag, attributes)
        left = sorted(((n, name) for name, begun in self.open.items() if name not in _ENDS_BY_ITSELF for n in begun), reverse=True)
        self.out.write("".join(f"</{name}>" for _, name in left))
        return self.out

    def _begin(self, tag: str, attributes: list) -> None:
        name = "div" if tag == "body" else tag
        if name == "img" and not self._img(dict(reversed(attributes))):
            return
        if name not in _VOID:
            if name not in _ENDS_BY_ITSELF:
                if self.deep == DEEPEST:
                    return
                self.deep += 1
            self.begun += 1
            open_ = self.open.setdefault(name, [])
            if len(open_) < DEEPEST:
                open_.append(self.begun)
        self.out.write(f"<{name}{self._attributes(tag, attributes)}>")

    def _close(self, tag: str) -> None:
        name = "div" if tag == "body" else tag
        if self.open.get(name):                                      # a stray end must not close what is around the email
            self.open[name].pop()
            self.deep -= name not in _ENDS_BY_ITSELF
            self.out.write(f"</{name}>")                             # a wrong order is left to the browser, which is good at it
        elif name == "br":
            self.out.write("<br>")

    def _img(self, a: dict) -> bool:
        """Whether a picture can be shown. If not, an empty field with its description takes its place."""
        there, sides = _BLANKS.sub("", a.get("src") or ""), [_SIZE.match(a.get(x) or "") for x in ("width", "height")]
        distant = there.lower().startswith(("http:", "https:", "//"))
        if distant and any(x and float(x[1]) <= 3 and not x[2] for x in sides):
            return False                                             # a dot nobody can see, there to tell the sender that you looked
        if self._picture(a.get("src") or ""):
            return True
        size = "".join(f"{name}:{x[1]}{x[2] or 'px'};" for name, x in zip(("width", "height"), sides) if x)
        self.out.write(f'<span class="email-archive-left-out" style="{size}{html.escape(self._css(a.get("style") or ""))}">{html.escape(a.get("alt") or "")}</span>')
        return False

    def _attributes(self, tag: str, attributes: list) -> str:
        out, styles, seen = [], [], set()
        for name, value in attributes:
            if name in seen:
                continue
            seen.add(name)
            if name == "href" and tag in ("a", "area"):
                there = _BLANKS.sub("", value)
                if there.startswith("#"):
                    out += [("href", there), ("target", "_self")]
                elif _SAFE_LINK.match(there):
                    out += [("href", value.strip()), ("rel", "noopener noreferrer nofollow")]
            elif name == "src" and tag == "img":
                out.append(("src", self._picture(value)))
            elif name == "background" and tag in ("body", "table", "td", "th", "tr"):
                there = self._picture(value)
                if there:
                    styles.append(f"background-image:url({_css_text(there)})")
            elif tag == "body" and name in ("bgcolor", "text") and re.fullmatch(r"\s*#?\w+\s*", value):
                styles.append(f"{'background-' if name == 'bgcolor' else ''}color:{value.strip()}")
            elif name == "style":
                styles.append(self._css(value))
            elif name in _ATTRIBUTES or name == "name" and tag in ("a", "map"):
                out.append((name, value))
        if styles:
            out.append(("style", ";".join(styles)))
        return "".join(f' {n}="{html.escape(v)}"' for n, v in out)

    def _picture(self, address: str) -> str:
        there = _BLANKS.sub("", address)
        if there[:4].lower() == "cid:":
            return self.picture(urllib.parse.unquote(there[4:])) or ""
        if _PICTURE_DATA.match(there):
            return there
        if there[:2] == "//":
            address = there = "https:" + there
        if not re.match(r"https?://", there, re.I):
            return ""
        self.left_out |= not self.pictures
        return address.strip() if self.pictures else ""

    def _css(self, css: str) -> str:
        """Style rules that fetch nothing. What is taken out leaves a blank, so that its two sides do not make something new."""
        def there(m):
            address = self._picture((m[1] or m[2] or m[3] or "").strip().strip("\"'"))
            return f"url({_css_text(address)})" if address else "none"
        return _CSS_URL.sub(there, _CSS_BAD.sub(" ", _CSS_COMMENT.sub(" ", _CSS_ESCAPE.sub(_css_letter, css))))


def _value(text: str) -> str:
    """The value of an attribute. In there, "&copy=1" is a piece of an address and no ©."""
    def one(m):
        if m[1] and (m[1] + m[2] not in html5 or not m[2] and text[m.end():m.end() + 1] == "="):
            return m[0]
        return message.unescape(m[0])
    return _REFERENCE.sub(one, text) if "&" in text else text


def _css_letter(m) -> str:
    """Letters written as numbers ("u\\72l"), as letters: only those can hide a word that matters here."""
    c = m[2] or chr(int(m[1], 16) if int(m[1], 16) < 128 else 0)
    return c if c.isalpha() or c == "-" else m[0]


def _css_text(address: str) -> str:
    return "'" + re.sub(r"['\"\\()\s<>]", lambda m: urllib.parse.quote(m[0]), address) + "'"


def clean(source: str, picture=lambda cid: "", pictures: bool = False, most: int = MOST_SHOWN) -> tuple[bytearray, bool, bool]:
    """The page of an email without anything that could act or reach out. Also: were pictures on the internet left out, and was it cut short."""
    c = _Cleaner(source, picture, pictures, most)
    return c.read(), c.left_out, c.cut


_ADDRESS = re.compile(r"(?:https?://|www\.)[^\s<>\"]*[^\s<>\"'.,;:!?)\]}]", re.I)


def plain(text: str, most: int = MOST_SHOWN) -> tuple[bytearray, bool, bool]:
    """Plain text as a page: addresses can be clicked, quoted lines stand back. It gives the same three answers as clean()."""
    out = _Written(b'<div class="email-archive-text">')
    for n, line in enumerate(message.lines_of(text)):
        cut = len(out) >= most
        if cut:
            break
        parts, at = [], 0
        for m in _ADDRESS.finditer(line):
            there = m[0] if m[0][:4].lower() == "http" else "http://" + m[0]
            parts.append(f'{html.escape(line[at:m.start()], quote=False)}<a href="{html.escape(there)}" rel="noopener noreferrer nofollow">'
                         f"{html.escape(m[0], quote=False)}</a>")
            at = m.end()
        parts.append(html.escape(line[at:], quote=False))
        made = "".join(parts)
        out.write(("\n" if n else "") + (f"<i>{made}</i>" if line.startswith(">") else made))
    out.write("</div>")
    return out, False, cut


_LOOK = """body{margin:0;padding:16px;font:15px/1.5 -apple-system,system-ui,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;overflow-wrap:break-word}
@media(min-width:480px){body{padding:16px 24px}}
img{max-width:100%}.email-archive-left-out{display:inline-block;max-width:100%;overflow:hidden;background:#8882;font-size:12px;line-height:1.4;vertical-align:top}
.email-archive-text{white-space:pre-wrap}.email-archive-text i{font-style:normal;opacity:.65}
.email-archive-image{display:block;margin:12px 0;height:auto}
.email-archive-inner{margin:16px 0;border:1px solid #8886;border-radius:8px;padding:12px}
.email-archive-head{margin:0 0 16px;padding:0 0 12px;border-bottom:1px solid #8886}.email-archive-head b{display:inline-block;min-width:5em}
"""
_LIGHT = ":root{color-scheme:light;background:#fff;color:#111}\n"
_BOTH = ":root{color-scheme:light dark}@media(prefers-color-scheme:dark){:root{background:#1b1e22;color:#e7eaee}a{color:#83bfe8}}\n"


def head_of(head, minutes: int = 0) -> str:
    """The lines above an email: from, to, when and what."""
    rows = [(name, ", ".join(f"{n} <{a}>" if n and a else n or a for n, a in message.people(head, name.lower()))) for name in ("From", "To", "Cc")]
    when = message.when(head.get("date"))
    rows.append(("Date", time.strftime("%a %d %b %Y %H:%M", time.gmtime(when - minutes * 60)) if when else str(head.get("date") or "")))
    rows.append(("Subject", message.decode_words(str(head.get("subject") or ""))))
    return '<div class="email-archive-head">' + "<br>".join(f"<b>{n}</b> {html.escape(v)}" for n, v in rows if v) + "</div>"


def page(mail: message.Mail, base: str, pictures: bool = False, with_head: bool = False, minutes: int = 0) -> bytes:
    """The whole email as one page. `base` is where its parts are fetched from."""
    def part_at(n: int) -> str:
        return f"{base}/part/{n}/picture"

    def picture(cid: str) -> str:
        n = mail.pictures.get(cid.lower())
        return part_at(n) if n is not None and mail.leaves[n].type in message.SHOWN else ""

    has_page = left_out = too_long = False
    room = MOST_SHOWN

    def made(blocks) -> bytes:
        nonlocal has_page, left_out, too_long, room
        out = []
        for what, *more in blocks:
            if what in ("html", "text"):
                has_page |= what == "html"
                shown, some, cut = clean(more[0].text(), picture, pictures, room) if what == "html" else plain(more[0].text(), room)
                left_out |= some
                too_long |= cut or more[0].is_long
                room -= len(shown)
                out.append(shown)
            elif what == "image":
                out.append(f'<img class="email-archive-image" src="{part_at(more[0])}" alt="">'.encode())
            else:
                begins = f'<div class="email-archive-inner">{head_of(more[0].head, minutes)}'.encode("utf-8", "replace")
                out.append(b"".join((begins, made(more[1]), b"</div>")))
        return b"\n".join(out)
    body = made(mail.body())
    made = None                                                      # it refers to itself, and would keep the email in memory
    if too_long:
        body += f'<p class="email-archive-inner">{TOO_LONG}</p>'.encode()
    head = (f"<!DOCTYPE html><html{' data-left-out' if left_out else ''}><head>"
            '<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="format-detection" content="telephone=no"><base target="_blank">'
            f"<title>{html.escape(mail.subject or '(no subject)')}</title><style>{_LIGHT if has_page or with_head else _BOTH}{_LOOK}</style></head><body>"
            f"{head_of(mail.top.head, minutes) if with_head else ''}")
    return b"".join((head.encode("utf-8", "replace"), body, b"</body></html>"))
