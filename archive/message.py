"""One email: when two copies of it are the same, and what is in it.

Nothing here touches the disk or the index. Python's own email parser is not used for the whole
email, only for single header lines: it needs many times an email's size in memory. Here the
email stays in one piece, and its parts are only marked.

Whatever a stranger sends, reading it takes time and memory in proportion to its size. So nothing
here goes over a text once for each of its pieces, or holds a list of all of them.
"""

from __future__ import annotations

import binascii
import calendar
import codecs
import email.message
import email.policy
import email.utils
import hashlib
import html
import inspect
import io
import mimetypes
import re
import time
import urllib.parse

# ------------------------------------------------------- when are two copies the same ---

# Lines that exporters and mail programs add to the top of an email. They differ from one
# copy to the next, so they are left out when two copies are compared.
ADDED = frozenset(b"""x-gm-thrid x-gmail-labels status x-status x-keywords x-uid x-uidl x-imapbase x-imap
    content-length lines x-mozilla-status x-mozilla-status2 x-mozilla-keys x-account-key
    x-uniform-type-identifier x-universally-unique-identifier""".split())
GOOGLES = (b"x-gm-thrid", b"x-gmail-labels")
# Some of those names a sender may have used for something of his own. Then it says something else than this.
_ADDED_SAY = {b"status": rb"[A-Z]{0,10}", b"x-status": rb"[A-Z]{0,10}", b"content-length": rb"\d*", b"lines": rb"\d*", b"x-uid": rb"\d*"}

MOST_FIELDS = 5000                                                   # header lines, not counting those that go on; more than that is no header
_HEAD_END = re.compile(rb"\r?\n\r?\n")
_ONE_FIELD = re.compile(rb"[^\n]*+(?:\n[ \t][^\n]*+)*+")
_BLANKS = bytes.maketrans(b"\t\n\r\x0b\x0c", b"     ")
_ONE_QUOTE = re.compile(rb"(?m)^>(?=>*From )")
_ALL_QUOTES = re.compile(rb"(?m)^>+(?=From )")
_BINARY = re.compile(rb"(?i)transfer-encoding:\s*(?:\([^()]*\)\s*)?\"?binary")


def _head_and_rest(raw: bytes) -> tuple[bytes, int]:
    """The header lines, and where the content starts (after the empty line)."""
    m = _HEAD_END.search(raw)
    return (raw[:m.start()], m.end()) if m else (raw.rstrip(b"\r\n"), len(raw))


def _fields(head: bytes) -> list[tuple[bytes, bytes]]:
    """The header lines as (name in small letters, the line with the ones that continue it)."""
    out: list[tuple[bytes, bytes]] = []
    at = 0
    while at <= len(head):
        if len(out) == MOST_FIELDS:
            out.append((b"", head[at:]))
            break
        line = _ONE_FIELD.match(head, at)[0]
        out.append((line.partition(b"\n")[0].partition(b":")[0].strip().lower(), line))
        at += len(line) + 1
    if out[0][1].lstrip(b">").startswith(b"From "):                 # the mailbox file's own line, left behind
        out.pop(0)
    return out


def _unfolded(line: bytes) -> bytes:
    """With single blanks only: where a line was folded says nothing."""
    line = line.translate(_BLANKS).strip(b" ")
    while b"  " in line:
        line = line.replace(b"  ", b" ")
    return line


def _is_binary(raw: bytes) -> bool:
    """Whether it holds data that is no text, sent as it is."""
    return b"\0" in raw or any(w in raw for w in (b"binary", b"Binary", b"BINARY")) and bool(_BINARY.search(raw))


def as_kept(raw: bytes, from_mailbox_file: bool = False) -> bytes:
    """The email as it is written to the disk: the original, as far as it can be had.

    Line ends become plain ones, and what a mailbox file adds is taken out again: Google's two
    lines, the ">" that is put before a line starting "From ", and the empty line at the end. An
    email that holds raw binary data keeps its line ends, because there they may be part of the data.
    """
    if b"\r\n" in raw and not _is_binary(raw):
        raw = raw.replace(b"\r\n", b"\n")
    if raw[:1] in (b"\xef", b"\r", b"\n"):                            # something stands before the first line: a byte order mark, an empty line
        bare = raw.lstrip(b"\xef\xbb\xbf\r\n")
        raw = bare if has_a_header(head_of(bare)) else raw
    head, at = _head_and_rest(raw)
    fields = _fields(head)
    if from_mailbox_file:
        fields = [f for f in fields if f[0] not in GOOGLES]
        for end in (b"\r\n", b"\n"):
            if raw.endswith(end * 2):
                raw = raw[:-len(end)]
                break
        if b"\n>From " in raw or b"\n>>" in raw:
            raw, at = raw[at:], 0
            raw = _ONE_QUOTE.sub(b"", raw)
    top = b"\n".join(line for _, line in fields)
    return b"".join((top, b"\n\n", memoryview(raw)[at:], b"" if raw.endswith(b"\n") or not from_mailbox_file else b"\n"))


def identity(kept: bytes) -> bytes:
    """32 bytes that are the same for two copies of one email, and different for two emails.

    Everything counts except what exporters are known to change: the lines in ADDED, how long
    header lines are folded, line ends, ">" before "From ", and empty lines at the very end.
    """
    head, at = _head_and_rest(kept)
    h = hashlib.sha256()
    for name, line in _fields(head):
        line = _unfolded(line)
        if name not in ADDED or name in _ADDED_SAY and not re.fullmatch(_ADDED_SAY[name], line.partition(b":")[2].strip()):
            h.update(line + b"\n")
    h.update(b"\n")
    end, content = len(kept), memoryview(kept)
    while end > at and kept[end - 1] in b"\r\n":
        end -= 1
    if b">From " in kept:
        for m in _ALL_QUOTES.finditer(kept, at, end):
            h.update(content[at:m.start()])
            at = m.end()
    h.update(content[at:end])
    return h.digest()


def gmail_labels(raw: bytes) -> str | None:
    """Google's label line, readable, or None if the email has none."""
    for name, line in _fields(_head_and_rest(raw[:200_000])[0]):
        if name == b"x-gmail-labels":
            return decode_words(b" ".join(piece.strip() for piece in line.split(b"\n")).partition(b":")[2])
    return None


# ------------------------------------------------------------------- reading text ---

# Names for alphabets that Python does not know, or that mail programs use loosely.
_ALPHABETS = {"iso-8859-1": "", "latin1": "", "latin-1": "", "us-ascii": "", "ascii": "", "ansi_x3.4-1968": "",
              "cp1252": "", "windows-1252": "", "x-user-defined": "", "x-unknown": "", "unknown-8bit": "", "utf-8": "", "utf8": "",
              "gb2312": "gb18030", "gbk": "gb18030", "x-gbk": "gb18030", "ks_c_5601-1987": "cp949", "euc-kr": "cp949",
              "shift_jis": "cp932", "x-sjis": "cp932", "windows-31j": "cp932", "iso-8859-8-i": "iso-8859-8",
              "iso-8859-6-i": "iso-8859-6", "unicode-1-1-utf-7": "utf-7", "cp-850": "cp850",
              "x-mac-roman": "mac_roman", "macintosh": "mac_roman"}
_NOT_ALPHABETS = {"idna", "punycode", "unicode_escape", "raw_unicode_escape", "undefined", "mbcs", "oem"}


def as_text(data: bytes, alphabet: str | None = None) -> str:
    """Bytes as text: in the alphabet they claim, else UTF-8, else Windows Latin. Never fails.

    What comes out can always be written down again. UTF-7 alone can say half a letter.
    """
    name = (alphabet or "").strip("\"' \t").lower()
    name = _ALPHABETS.get(name, name)                                # "" for those often claimed when it is really UTF-8
    try:
        if name and codecs.lookup(name).name.replace("-", "_") in _NOT_ALPHABETS:
            name = ""
    except (LookupError, ValueError):
        name = ""
    for alphabet, errors in ((name, "strict"), ("utf-8", "strict"), (name or "cp1252", "replace")):
        try:
            if alphabet:
                text = data.decode(alphabet, errors)
                return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace") if "7" in alphabet else text
        except (UnicodeError, LookupError, ValueError):              # LookupError: a codec that is not for text
            continue
    return data.decode("cp1252", "replace")


_WORD = re.compile(r"=\?([^?\s]{1,40})\?([bBqQ])\?([^?]*)\?=")


def decode_words(value: str | bytes) -> str:
    """A header's text. "=?utf-8?Q?...?=" is decoded; bare accented letters are read as they are."""
    s = as_text(value) if isinstance(value, bytes) else value
    if "=?" not in s:
        return " ".join(s.split())
    out: list[str] = []
    waiting: list = []                                               # [alphabet, bytes] of words that belong together
    at = 0
    for m in _WORD.finditer(s):
        gap = s[at:m.start()]
        at = m.end()
        alphabet, body = m[1].split("*")[0].lower(), m[3]
        if m[2] in "bB":
            data = from_base64(body.encode("ascii", "ignore"))
        else:
            data = re.sub(rb"=([0-9A-Fa-f]{2})", lambda x: bytes([int(x[1], 16)]), body.replace("_", " ").encode("utf-8", "replace"))
        if waiting and not gap.strip() and waiting[0] == alphabet:   # a letter may be cut in two between them
            waiting[1] += data
            continue
        if waiting:
            out.append(as_text(waiting[1], waiting[0]))
            gap = gap if gap.strip() else ""
        out.append(gap)
        waiting = [alphabet, data]
    if waiting:
        out.append(as_text(waiting[1], waiting[0]))
    out.append(s[at:])
    return " ".join("".join(out).split())


_NOT_BASE64 = bytes(set(range(256)) - set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"))


def from_base64(data) -> bytes:
    """Decoded, whatever its faults: strange letters are skipped, and it may stop early or be cut off."""
    pad = re.search(rb"=", data)
    rest = bytes(data[pad.start():]).strip(b"= \t\r\n") if pad else b""
    if rest:                                                         # it ends here. What follows is either more of it, or a footer
        out = bytearray(from_base64(data[:pad.start()]))
        if not re.search(rb"[^A-Za-z0-9+/=\r\n]", rest):
            for m in re.finditer(rb"[^=]+", rest):
                out += from_base64(m[0])
        return bytes(out)
    try:
        return binascii.a2b_base64(data)
    except (binascii.Error, ValueError):
        data = bytes(data).translate(None, _NOT_BASE64)
        data = data[:len(data) - (len(data) % 4 == 1)]
        return binascii.a2b_base64(data + b"=" * (-len(data) % 4))


def _from_uu(data: bytes) -> bytes:
    out, inside = bytearray(), False
    for line in io.BytesIO(data):
        line = line.rstrip(b"\r\n")
        if not inside:
            inside = line.startswith(b"begin ")
        elif line.strip() == b"end":
            break
        else:
            try:
                out += binascii.a2b_uu(line)
            except binascii.Error:                                   # a line too long, as some programs write it
                n = (((line[0] - 32) & 63) * 4 + 5) // 3
                try:
                    out += binascii.a2b_uu(line[:n])
                except binascii.Error:
                    pass
    return bytes(out)


_TAG = re.compile(r"</?([a-zA-Z][a-zA-Z0-9:]*)")
_BLOCK = frozenset("p div br tr li h1 h2 h3 h4 h5 h6 table blockquote pre hr ul ol dt dd section article header footer".split())
_SKIPPED = {n: re.compile(r"</" + n + r"\b", re.I) for n in ("script", "style", "title")}


_LONG_NUMBER = re.compile(r"&#[0-9]{9,};?")                          # Python refuses to count that far


def unescape(text: str) -> str:
    """ "&amp;" and the like as the letters they stand for."""
    return html.unescape(_LONG_NUMBER.sub("\ufffd", text) if "&#" in text else text)


_BLANK = {c: " " for c in range(0x3001) if chr(c).isspace() and c != 10}      # every kind there is, but for the end of a line


def _tidy(text: str) -> str:
    """Without needless blanks, and with no more than one empty line in a row."""
    text = text.translate(_BLANK)
    for some, fewer in (("  ", " "), (" \n", "\n"), ("\n ", "\n"), ("\n\n\n", "\n\n")):
        while some in text:
            text = text.replace(some, fewer)
    return text.strip()


def text_from_html(h: str, most: int = 1 << 62) -> str:
    """The words of a web page, without its tags; about `most` letters of them."""
    out = io.StringIO()
    at, end, size = 0, len(h), 0
    while at < end and size < most:
        i = h.find("<", at)
        i = end if i < 0 else i
        out.write(h[at:min(i, at + most - size)])
        if i == end:
            break
        size += i - at
        if h.startswith("<!--", i):
            j = h.find("-->", i + 4)
            at = end if j < 0 else j + 3
            continue
        m = _TAG.match(h, i)
        if not m and not h.startswith(("<!", "<?"), i):
            out.write("<")
            at = i + 1
            continue
        j = h.find(">", i)
        if j < 0:
            break
        at = j + 1
        name = m[1].lower() if m else ""
        if name in _SKIPPED and h[i + 1] != "/":
            close = _SKIPPED[name].search(h, at)
            if not close:
                break
            j = h.find(">", close.end())
            at = end if j < 0 else j + 1
        out.write("\n" if name in _BLOCK else " " if name in ("td", "th") else "")
    return _tidy(unescape(out.getvalue()))


def lines_of(text: str):
    """Its lines, one after the other."""
    at = 0
    while at <= len(text):
        stop = text.find("\n", at)
        stop = len(text) if stop < 0 else stop
        yield text[at:stop]
        at = stop + 1


def _flowed(text: str, drop_space: bool) -> str:
    """Lines that were only broken to fit, joined again (what a sender means by "format=flowed")."""
    out, depth_before, soft = io.StringIO(), 0, False
    for n, line in enumerate(lines_of(text)):
        line = line.rstrip("\r")
        depth = len(line) - len(line.lstrip(">"))
        body = line[depth:].removeprefix(" ")
        if not soft or depth != depth_before:
            out.write(("\n" if n else "") + ">" * depth + (" " if depth else ""))
        soft, depth_before = body.endswith(" ") and body != "-- ", depth
        out.write(body[:-1] if soft and drop_space else body)
    return out.getvalue()


# --------------------------------------------------------------- what is in an email ---

DEPTH = 40                                                           # emails inside emails inside emails
MOST_PARTS = 5000                                                    # of one email
MOST_INSIDE = 60_000_000                                             # bytes of emails inside it that have to be decoded, all of them together
MOST_READ = 20_000_000                                               # bytes of one text; the file keeps all of it
MOST_OF_A_FIELD = 200_000                                            # bytes of one header line with those that continue it
MOST_OF_A_TYPE = 10_000                                              # the same for Content-Type and its kin, which take Python long to take apart
_FIELD = re.compile(rb"[!-9;-~]+[ \t]*:")
_USUAL = re.compile(rb"(?i)(?:from|to|cc|subject|date|received|message-id|mime-version|content-type|content-transfer-encoding)[ \t]*:")


def _goes_on(data: bytes, at: int, end: int) -> bool:
    """Whether the header goes on after a line that does not belong in one: some server has broken a long line in two."""
    for _ in range(20):
        stop = data.find(b"\n", at, end)
        if stop < 0 or not data[at:stop].strip():
            return False
        if _USUAL.match(data, at):
            return True
        at = stop + 1
    return False


def _header(data: bytes, start: int, end: int) -> tuple[email.message.Message, int]:
    """The header lines that begin at start, and where the content after them begins."""
    head = email.message.Message(policy=email.policy.compat32)
    held: list[bytes] = []

    def keep():
        if held:
            name, _, value = b"\n".join(held).partition(b":")
            name = as_text(name[:1000]).strip()
            head[name] = as_text(value.strip()[:MOST_OF_A_TYPE if name.lower().startswith("content-") else MOST_OF_A_FIELD])
            held.clear()
    at, fields, size = start, 0, 0
    while at < end:
        stop = data.find(b"\n", at, end)
        stop = end if stop < 0 else stop + 1
        line = data[at:stop].rstrip(b"\r\n")
        if not line:
            at = stop
            break
        goes_on = line[:1] in (b" ", b"\t") and held
        if not goes_on and fields < MOST_FIELDS and _FIELD.match(line):
            keep()
            held.append(line)
            fields, size = fields + 1, len(line)
        elif goes_on or held and _goes_on(data, stop, end):
            if size < MOST_OF_A_FIELD:
                held.append(line if goes_on else b" " + line)
            size += len(line)
        elif not (at == start and line.lstrip(b">").startswith(b"From ")):
            break                                                    # not a header line: the content begins here
        at = stop
    keep()
    return head, at


def _pieces(data: bytes, start: int, end: int, boundary: bytes, most: int) -> list[tuple[int, int]]:
    """Where the parts between a boundary's lines are."""
    mark, tail = b"--" + boundary, re.compile(rb"(--)?[ \t]*(?:\r?\n|\r?$)")
    out: list[tuple[int, int]] = []
    opened, at = -1, max(start - 1, 0)                               # at: the line end that may come before a boundary
    while len(out) < most:
        i = 0 if at == 0 and data.startswith(mark) else data.find(b"\n" + mark, at, end) + 1
        if i == 0 and at:
            break
        m = tail.match(data, i + len(mark), end) if i or data.startswith(mark) else None
        if not m:                                                    # a longer boundary that begins the same, or none
            at = i + len(mark)
            continue
        if opened >= 0:
            stop = max(i - 1, opened)                                # the line end before a boundary belongs to it
            out.append((opened, stop - (stop > opened and data[stop - 1] == 13)))
        opened, at = m.end(), m.end() - 1
        if m[1]:
            return out
    if opened >= 0 and len(out) < most:                              # the last boundary is missing: the email was cut off
        out.append((opened, end))
    return out


class Part:
    """One part of an email: its header lines, and where in the email its content is."""
    __slots__ = ("data", "head", "start", "end", "type", "parts")

    def __init__(self, data: bytes, start: int, end: int, depth: int = 0, usual: str = "text/plain", left: list[int] | None = None):
        left = left or [MOST_PARTS, MOST_INSIDE]                     # how many more there may be, counted by all of them together
        left[0] -= 1
        self.data, self.end, self.parts = data, end, []
        self.head, self.start = _header(data, start, end)
        self.type = self._ask(lambda h: h.get_content_type(), "text/plain") if "content-type" in self.head else usual
        if depth > DEPTH or left[0] < 1:
            return
        if self.type.startswith("multipart/"):
            boundary = self._ask(lambda h: h.get_boundary(), "") or ""
            inner = "message/rfc822" if self.type == "multipart/digest" else "text/plain"
            for a, b in _pieces(data, self.start, end, boundary.encode("utf-8", "replace"), left[0]) if boundary else ():
                if left[0] > 0:
                    self.parts.append(Part(data, a, b, depth + 1, inner, left))
        elif self.type in ("message/rfc822", "message/global") and self.start < end:
            if self.encoding in ("base64", "quoted-printable"):      # not allowed, but done
                left[1] -= self.size
                if left[1] >= 0:
                    inside = self.content()
                    self.parts.append(Part(inside, 0, len(inside), depth + 1, left=left))
            else:
                self.parts.append(Part(data, self.start, end, depth + 1, left=left))

    def _ask(self, what, otherwise):
        try:
            return what(self.head)
        except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
            return otherwise

    @property
    def encoding(self) -> str:
        return str(self.head.get("content-transfer-encoding") or "").split(";")[0].strip().lower()

    @property
    def is_attachment(self) -> bool:
        return self._ask(lambda h: h.get_content_disposition(), None) == "attachment"

    @property
    def is_email(self) -> bool:
        return self.type in ("message/rfc822", "message/global") and bool(self.parts)

    @property
    def is_long(self) -> bool:
        """Whether text() leaves out its end."""
        return self.end - self.start > MOST_READ

    @property
    def size(self) -> int:
        """About how big the content is, without decoding it."""
        return (self.end - self.start) * (73 if self.encoding == "base64" else 100) // 100

    def content(self, most: int | None = None) -> bytes:
        """What this part holds, decoded; with `most`, only what that many bytes of the email say."""
        raw, how = memoryview(self.data)[self.start:self.end if most is None else min(self.end, self.start + most)], self.encoding
        if how == "base64":
            return from_base64(raw)
        if how == "quoted-printable":
            return binascii.a2b_qp(raw)
        if how in ("x-uuencode", "uuencode", "uue", "x-uue"):
            return _from_uu(bytes(raw))
        return bytes(raw)

    def text(self) -> str:
        """What this part says. For a web page, with its tags."""
        data = self.content(MOST_READ)
        alphabet = self._ask(lambda h: h.get_content_charset(), None)
        if self.type == "text/html" and not alphabet:
            m = re.search(rb"(?i)charset\s*=\s*[\"']?([\w.:-]+)", data[:3000])
            alphabet = m[1].decode("ascii") if m else None
        text = as_text(data, alphabet).replace("\r\n", "\n")
        if self.type == "text/plain" and str(self._ask(lambda h: h.get_param("format"), "") or "").lower() == "flowed":
            text = _flowed(text, str(self._ask(lambda h: h.get_param("delsp"), "") or "").lower() == "yes")
        return text

    def file_name(self) -> str:
        return clean_name(decode_words(str(self._ask(lambda h: h.get_filename(), "") or "")))


class File:
    """Something attached to an email: its number in the email, its name, its type and the part it is."""
    __slots__ = ("n", "name", "type", "part")

    def __init__(self, n: int, name: str, part: Part):
        self.n, self.name, self.type, self.part = n, name, part.type, part


_SIGNATURES = {"application/pkcs7-signature", "application/x-pkcs7-signature", "application/pgp-signature", "application/pgp-encrypted"}
_CID = re.compile(r"""cid:([^"'\s<>)\\]{1,400})""", re.I)
SHOWN = {"image/jpeg", "image/jpg", "image/pjpeg", "image/png", "image/gif", "image/webp", "image/bmp"}
SMALL_PICTURE = 40_000                                               # shown in the text anyway: a logo, not a photo


def head_of(kept: bytes) -> email.message.Message:
    """Only the header lines of an email."""
    return _header(kept, 0, len(kept))[0]


def is_cut_off(raw: bytes | bytearray) -> bool:
    """Whether the end of an email is missing, as far as its parts tell: its last boundary is not there."""
    try:
        boundary = head_of(bytes(raw[:200_000])).get_boundary() or ""
    except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
        return False
    return bool(boundary) and raw.rfind(b"--" + boundary.encode("utf-8", "replace") + b"--") < 0


# Mail on a Mac puts this line at the head of a part, and nothing after the head, when it had not fetched the attachment yet.
_NOT_FETCHED = re.compile(rb"\n--[^\n]*+\n(?=(?:[^\n]++\n){0,50}?X-Apple-Content-Length:)(?:[^\n]++\n){1,60}+(?:\n\s*+(?:--|\Z)|\Z)")


def lacks_attachments(kept: bytes) -> bool:
    """Whether an attachment is missing because the Mac it comes from had not fetched it."""
    return b"\nX-Apple-Content-Length:" in kept and bool(_NOT_FETCHED.search(kept))


def has_a_header(head: email.message.Message) -> bool:
    return any(head.get(name) for name in ("from", "date", "subject", "to", "message-id", "received"))


class Mail:
    """An email, opened. Reading never fails: what cannot be made out is left empty."""

    def __init__(self, kept: bytes):
        self.top = Part(kept, 0, len(kept))
        self.leaves: list[Part] = []                                 # every part that is not only a wrapper, in order
        self._walk(self.top)
        self.pictures: dict[str, int] = {}                           # those the email's own page can refer to by "cid:"
        for n, part in enumerate(self.leaves):
            cid = str(part.head.get("content-id") or "").strip().strip("<>").lower()
            if cid:
                self.pictures.setdefault(cid, n)
        self._in_text: set[int] | None = None

    def _walk(self, part: Part) -> None:
        if not part.parts or part.is_email:
            self.leaves.append(part)
        for p in part.parts:
            self._walk(p)

    # ---- the header

    def header(self, name: str) -> str:
        return decode_words(str(self.top.head.get(name) or "")[:20_000])

    @property
    def subject(self) -> str:
        return self.header("subject")[:1000]

    def people(self, name: str) -> list[tuple[str, str]]:
        """(name, address) pairs of From, To, Cc or Bcc."""
        return people(self.top.head, name)

    def date(self, otherwise: int | None = None) -> int | None:
        """When it was sent, in seconds since 1970. A missing or impossible date gives way to when it was received."""
        sent = when(self.top.head.get("date"))
        got = when(str(self.top.head.get("received") or "").rpartition(";")[2]) or otherwise
        latest = (got or int(time.time())) + 2 * 86400
        return sent if sent is not None and sent <= latest else got

    def thread(self) -> int | None:
        """The same number for every email of one conversation, made from the first email's own ID."""
        for name in ("references", "in-reply-to", "message-id"):
            m = re.search(r"<([^<>\s]+)>", str(self.top.head.get(name) or ""))
            if m:
                return int.from_bytes(hashlib.sha256(m[1].encode("utf-8", "replace")).digest()[:8], "big", signed=True)
        return None

    # ---- the parts

    def _is_body(self, part: Part) -> bool:
        if part.is_attachment or part.file_name():
            return False
        return (part.type.startswith("text/") and part.type != "text/calendar"
                or part.type.startswith("multipart/") or part.type == "message/delivery-status")

    def _show(self, part: Part, number: dict[int, int], related: bool = False) -> list[tuple]:
        if part.is_email:
            return [("email", part.parts[0], self._show(part.parts[0], number))]
        if part.parts:
            inner = [self._show(p, number, related or part.type == "multipart/related") for p in part.parts]
            if part.type == "multipart/alternative":                 # the same thing said twice: take the richer one
                rich = [i for i in inner if any(x[0] == "html" for x in i)]
                full = [i for i in inner if i]
                return rich[-1] if rich else full[-1] if full else []
            return [x for i in inner for x in i]
        if self._is_body(part):
            return [("html" if part.type == "text/html" else "text", part)] if part.end > part.start else []
        if part.type in SHOWN and not part.is_attachment and not related:
            return [("image", number[id(part)])]
        return []

    def body(self) -> list[tuple]:
        """What to show, in order: ("html", part), ("text", part), ("image", its number), ("email", part, what is in it)."""
        blocks = self._show(self.top, {id(p): n for n, p in enumerate(self.leaves)})
        if not blocks:                                               # its only text carries a file name: show it all the same
            blocks = [("html" if p.type == "text/html" else "text", p) for p in self.leaves[:1] if p.type in ("text/plain", "text/html")]
        return blocks

    def pictures_in_text(self) -> set[int]:
        """Which parts are pictures that the email's own page shows."""
        if self._in_text is None:
            found = set()
            for part in self.leaves if self.pictures else ():
                if part.type == "text/html" and self._is_body(part):
                    for cid in _CID.findall(part.text()):
                        n = self.pictures.get(urllib.parse.unquote(unescape(cid)).lower())
                        if n is not None and self.leaves[n].type.startswith("image/"):
                            found.add(n)
            self._in_text = found                                    # only now: others may be asking at the same time
        return self._in_text

    def pictures_shown(self) -> set[int]:
        """Which parts are pictures that can be seen when the email is read, in its page or between its lines."""
        out, waiting = set(self.pictures_in_text()), [self.body()]
        while waiting:
            for what, *more in waiting.pop():
                if what == "image":
                    out.add(more[0])
                elif what == "email":
                    waiting.append(more[1])
        return out

    def files(self) -> list[File]:
        """What is attached. Small pictures that the text already shows, and signatures, are not listed."""
        out = []
        for n, part in enumerate(self.leaves):
            if part.type in _SIGNATURES or self._is_body(part) or part.type.startswith("image/") and (
                    part.size < SMALL_PICTURE and n in self.pictures_in_text()):
                continue
            out.append(File(n, part.file_name() or _made_up_name(part, n), part))
        return out

    def text(self, most: int = 1 << 62) -> str:
        """The words of the email itself, for searching and for the line under its subject; about `most` letters of them."""
        plain, rich, left = [], [], {"plain": most, "rich": most}
        for part in self.leaves:
            if not self._is_body(part):
                continue
            page = part.type == "text/html"
            into, kind = (rich, "rich") if page else (plain, "plain")
            if left[kind] > 0:
                into.append(text_from_html(part.text(), left[kind]) if page else part.text()[:left[kind]])
                left[kind] -= len(into[-1])
        a, b = "\n".join(plain).strip(), "\n".join(rich).strip()
        if not a or len(a) < len(b) // 2:                            # "to read this, use a browser" and the like
            return (a + "\n" + b).strip()
        return a


class Raw(Mail):
    """An email that cannot be taken apart, as the plain text it is."""

    def __init__(self, kept: bytes):
        super().__init__(b"Content-Type: text/plain; charset=utf-8\n\n" + as_text(kept[:MOST_READ + 1]).encode("utf-8", "replace"))


def opened(kept: bytes) -> Mail:
    """An email, opened, and looked at from all sides at once. Whatever is wrong with one, it can be shown and found."""
    try:
        mail = Mail(kept)
        mail.date(), mail.thread(), mail.subject, mail.body(), mail.files()
        for name in ("from", "sender", "return-path", "to", "cc", "bcc", "reply-to"):
            mail.people(name)
        return mail
    except Exception:                                                # what it is does not matter: there is another way
        return Raw(kept)


_NOT_STRICT = {"strict": False} if "strict" in inspect.signature(email.utils.getaddresses).parameters else {}    # older ones never are


def people(head: email.message.Message, name: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for value in (head.get_all(name) or [])[:20]:
        value = " ".join(str(value)[:200_000].split())
        try:
            pairs = email.utils.getaddresses([value], **_NOT_STRICT)
        except (ValueError, IndexError, RecursionError):
            pairs = []
        if value and not any("@" in a for _, a in pairs):            # no address in it: show what it says
            pairs = [(value, "")]
        out += [(decode_words(n)[:300], decode_words(a)[:300]) for n, a in pairs[:2000] if n or a]
    return out


EARLIEST = 315532800                                                 # 1980: before that, a clock was never set


def when(value) -> int | None:
    """A date as emails write it, in seconds since 1970."""
    try:
        t = email.utils.parsedate_tz(str(value or ""))
        n = int(email.utils.mktime_tz(t)) if t else 0
    except (ValueError, OverflowError, TypeError, IndexError):
        return None
    return n if n >= EARLIEST else None


_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_SEPARATOR_DATE = re.compile(r"\b([a-z]{3}) +(\d{1,2}) +(\d{1,2}):(\d\d)(?::(\d\d))?(.*?)(?<![\d+-])(\d{4})(?!\d)")


def separator_date(line: bytes) -> int | None:
    """The date on a mailbox file's "From " line. Only used for an email that has none of its own."""
    m = _SEPARATOR_DATE.search(line.decode("latin-1").lower())
    if not m or m[1] not in _MONTHS:
        return None
    zone = re.search(r"([+-])(\d\d)(\d\d)\b", m[6])
    shift = (int(zone[2]) * 3600 + int(zone[3]) * 60) * (-1 if zone[1] == "+" else 1) if zone else 0
    try:
        n = calendar.timegm((int(m[7]), _MONTHS[m[1]], int(m[2]), int(m[3]), int(m[4]), int(m[5] or 0))) + shift
    except (ValueError, OverflowError):
        return None
    return n if n >= EARLIEST else None


def clean_name(name: str) -> str:
    """A file name that is safe to show, to save and to put in an address."""
    name = re.split(r"[/\\]", name.rstrip("/\\ "))[-1]
    name = re.sub(r"[\x00-\x1f\x7f-\x9f:*?\"<>|\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\ud800-\udfff]+", "_", name).strip(" .")
    if len(name) > 150:
        stem, dot, end = name.rpartition(".")
        name = stem[:140] + dot + end if dot and len(end) <= 9 else name[:150]
    return name


def _made_up_name(part: Part, n: int) -> str:
    if part.is_email:
        return (clean_name(decode_words(str(part.parts[0].head.get("subject") or "")))[:80].strip() or "email") + ".eml"
    if part.type == "text/calendar":
        return "invitation.ics"
    return f"{'picture' if part.type.startswith('image/') else 'file'}-{n + 1}{mimetypes.guess_extension(part.type) or ''}"
