"""One email: when two copies are the same, what is written to the disk, and what is read out of it."""

import base64
import binascii
import email
import email.policy
import gc
import quopri
import random
import re
import tracemalloc
import unittest

from support import Test, google, mail, mbox, with_file, within

from archive import exports, message, show


def identity(raw: bytes, from_mailbox_file: bool = False) -> bytes:
    return message.identity(message.as_kept(raw, from_mailbox_file))


def cut(box: bytes) -> list[exports.Found]:
    """The emails in a mailbox file."""
    m = exports._Mailbox("x.mbox", "x")
    return [*m.feed(box), *m.end()]


LETTER = with_file("About the van", "list of things.pdf", "application/pdf", bytes(range(256)) * 9, "Hello Bob,\n\nFrom here it is 20 km.\n>From the hill you see it.\n"
                   "  two spaces first\ntrailing spaces  \n\n\nAnn\n", received="from a.example by b.example;\n Fri, 7 Mar 2014 14:32:05 +0000",
                   cc="Cleo <cleo@example.net>,\n\tDan <dan@example.net>", bcc="eve@example.net")


class SameEmail(Test):
    def test_line_ends(self):
        self.assertEqual(identity(LETTER), identity(LETTER.replace(b"\n", b"\r\n")))

    def test_googles_mailbox_file(self):
        (found,) = cut(google(("Inbox,Opened", LETTER)))
        self.assertEqual(identity(LETTER), identity(found.raw, True))

    def test_googles_labels_changed_since(self):
        a, b = (cut(google((labels, LETTER)))[0].raw for labels in ("Inbox,Unread", '"Work, old",Archived,Opened'))
        self.assertNotEqual(a, b)
        self.assertEqual(identity(a, True), identity(b, True))

    def test_a_macs_mailbox_file(self):
        (found,) = cut(mbox(LETTER))
        self.assertEqual(identity(LETTER), identity(found.raw, True))

    def test_lines_that_mail_programs_add(self):
        for line in (b"Status: RO\n", b"X-Status: A\n", b"X-UID: 1234\n", b"Content-Length: 99\n", b"X-Mozilla-Keys: work\n",
                     b"X-Universally-Unique-Identifier: 1\n"):
            self.assertEqual(identity(LETTER), identity(line + LETTER), line)

    def test_header_lines_folded_in_another_place(self):
        other = LETTER.replace(b"cleo@example.net>,\n\tDan", b"cleo@example.net>, Dan").replace(b"b.example;\n Fri", b"b.example;\n\t  Fri")
        self.assertNotEqual(other, LETTER)
        self.assertEqual(identity(LETTER), identity(other))

    def test_empty_lines_at_the_end(self):
        self.assertEqual(identity(LETTER), identity(LETTER + b"\n\n\n"))
        self.assertEqual(identity(LETTER), identity(LETTER.rstrip(b"\n")))

    def test_what_is_kept_is_the_same_email_as_what_came(self):
        for raw in (LETTER, LETTER.replace(b"\n", b"\r\n"), google(LETTER)[60:]):
            kept = message.as_kept(raw)
            self.assertEqual(message.identity(kept), message.identity(message.as_kept(kept)))


    def test_a_byte_order_mark_or_an_empty_line_before_the_first(self):
        for before in (b"\xef\xbb\xbf", b"\n", b"\r\n\r\n"):
            self.assertEqual(message.as_kept(before + LETTER), LETTER)
        self.assertEqual(message.as_kept(b"\n\nNote: only text\n"), b"\n\nNote: only text\n")


class DifferentEmail(Test):
    def test_lines_of_the_senders_own_that_have_the_name_of_an_added_one(self):
        for a, b in ((b"Status: paid\n", b"Status: open\n"), (b"Lines: two\n", b"Lines: three\n")):
            self.assertEqual(len({identity(a + LETTER), identity(b + LETTER), identity(LETTER)}), 3, a)

    def test_empty_lines_at_the_beginning(self):
        self.assertNotEqual(identity(mail(text="x\n")), identity(mail(text="\nx\n")))

    def test_line_ends_in_raw_data(self):
        """One of the two copies has been damaged by a program that changed line ends: nobody can say which."""
        a, b = (b"Subject: x\nContent-Type: image/png; name=a.png\nContent-Transfer-Encoding: binary\n\n" + x for x in (b"\x89PNG\r\n\x1a\n\0", b"\x89PNG\n\x1a\n\0"))
        self.assertNotEqual(identity(a), identity(b))

    def test_anything_else_makes_another_email(self):
        changes = {"a letter": (b"20 km", b"21 km"), "a space at a line's end": (b"spaces  \n", b"spaces \n"), "a space at its beginning": (b"  two", b" two"),
                   "an empty line": (b"\n\n\nAnn", b"\n\nAnn"), "the subject": (b"About the van", b"About the Van"), "a second": (b"14:32:00", b"14:32:01"),
                   "who sent it": (b"ann@example.com", b"anne@example.com"), "a receiver": (b"dan@example.net", b"don@example.net"),
                   "a hidden receiver": (b"Bcc: eve@example.net\n", b""), "its number": (b"<About.the.van@", b"<About.the.van2@"),
                   "its way": (b"from a.example", b"from c.example"), "a file's name": (b"list of things.pdf", b"list of thinks.pdf")}
        met = {identity(LETTER): "the letter"}
        for what, (a, b) in changes.items():
            other = LETTER.replace(a, b)
            self.assertNotEqual(other, LETTER, what)
            self.assertNotIn(identity(other), met, what)
            met[identity(other)] = what

    def test_one_byte_of_a_file(self):
        data = bytearray(bytes(range(256)) * 40)
        met = set()
        for n in range(0, len(data), 97):
            data[n] ^= 1
            met.add(identity(with_file("x", "a.bin", "application/octet-stream", bytes(data))))
        self.assertEqual(len(met), len(range(0, len(data), 97)))


class Kept(Test):
    """What is written to the disk."""

    def test_the_original_with_plain_line_ends(self):
        self.assertEqual(message.as_kept(LETTER.replace(b"\n", b"\r\n")), LETTER)

    def test_what_a_mailbox_file_added_is_gone(self):
        self.assertEqual(message.as_kept(cut(google(("Inbox", LETTER)))[0].raw, True), LETTER)

    def test_quoting_is_undone_once(self):
        raw = mail(text="From a\n>From b\n>>From c\n> From d\n")
        self.assertEqual(message.as_kept(cut(google(raw))[0].raw, True), raw)

    def test_quoting_in_a_single_file_stays(self):
        raw = mail(text=">From b\n")
        self.assertEqual(message.as_kept(raw), raw)

    def test_binary_data_keeps_its_line_ends(self):
        data = b"\x00\r\n\n\r\xff" * 50
        raw = (b"Subject: x\r\nMIME-Version: 1.0\r\nContent-Type: application/octet-stream; name=a.bin\r\nContent-Transfer-Encoding: binary\r\n\r\n" + data + b"end")
        self.assertEqual(message.Mail(message.as_kept(raw)).leaves[0].content().rstrip(b"\n"), data + b"end")

    def test_raw_data_that_is_not_declared_or_oddly(self):
        data = b"\x89PNG\r\n\x1a\n" + bytes(range(1, 256)) * 3 + b"\r\n\r\nend"
        for how, nul in ((b"Content-Transfer-Encoding: BINARY", b""), (b"Content-Transfer-Encoding:\r\n binary", b""), (b"Content-Transfer-Encoding: (raw) binary", b""), (b"Content-Transfer-Encoding: 8bit", b"\0"), (b"X-Nothing: 1", b"\0")):
            raw = b"Subject: x\r\nMIME-Version: 1.0\r\nContent-Type: image/png; name=a.png\r\n" + how + b"\r\n\r\n" + data + nul + b"\r\n"
            for came in (raw, cut(google(raw.replace(b"\r\n", b"\n")))[0].raw.split(b"\r\n", 2)[2]):
                self.assertIn(b"\r\n\x1a", message.Mail(message.as_kept(raw)).leaves[0].content(), how)
            self.assertIn(data + nul, message.as_kept(raw), how)

    def test_empty_lines_at_both_ends_of_a_file_are_kept(self):
        raw = mail(content_type="text/csv; name=t.csv", content_disposition="attachment", text="\n\nname;sum\na;1\n\n\n")
        self.assertEqual(message.as_kept(raw), raw)
        for box in (google(raw), mbox(raw)):                         # these two strip the end when they write
            self.assertIn(b"\n\n\n\nname;sum\na;1\n", b"\n" + message.as_kept(cut(box)[0].raw, True))
        exact = b"From a@b.example Fri Mar  7 14:32:00 2014\n" + raw + b"\n"      # as the rule for such files says: one empty line more
        self.assertEqual(message.as_kept(cut(exact)[0].raw, True), raw)

    def test_only_a_header_and_no_header(self):
        self.assertEqual(message.as_kept(b"Subject: x"), b"Subject: x\n\n")
        self.assertEqual(message.Mail(message.as_kept(b"Subject: x")).subject, "x")
        for raw in (b"", b"\n", b"\n\n\n", b"no header here", b"\x00\x01"):
            message.Mail(message.as_kept(raw)).text()


class NotFetched(Test):
    def test_an_attachment_the_mac_had_not_fetched(self):
        whole = with_file("x", "a.pdf", "application/pdf", b"%PDF-1.4").replace(b"base64\n\n", b"base64\nX-Apple-Content-Length: 12\n\n")
        at = whole.index(b"12\n\n") + 3
        for what, raw, lacks in (("there", whole, False), ("not there", whole[:at] + whole[whole.index(b"\n--b1--"):], True), ("not there, and the last", whole[:at], True),
                                 ("empty, and nobody says why", with_file("x", "a.txt", "text/plain", b""), False), ("a text about it", mail(text="X-Apple-Content-Length: 1\nis what it says\n"), False)):
            self.assertEqual(message.lacks_attachments(message.as_kept(raw)), lacks, what)


class AgainstPythonsReader(Test):
    """Random emails, taken apart by this program and by Python's own parser: the same parts, names and bytes."""

    def part(self, r: random.Random, depth: int) -> tuple[list[bytes], bytes]:
        if depth < 4 and r.random() < .35:
            mark = b"=_%x" % r.getrandbits(70)
            body = b"preamble\n" if r.random() < .3 else b""
            for head, inside in [self.part(r, depth + 1) for _ in range(r.randint(1, 4))]:
                body += b"--" + mark + r.choice([b"", b"", b" "]) + b"\n" + b"".join(x + b"\n" for x in head) + b"\n" + inside + b"\n"
            if r.random() < .85:
                body += b"--" + mark + b"--" + r.choice([b"\n", b"", b"\nepilogue\n"])
            return [b'Content-Type: multipart/%s; boundary="%s"' % (r.choice([b"mixed", b"alternative", b"related"]), mark)], body
        if depth < 4 and r.random() < .12:
            head, inside = self.part(r, depth + 1)
            return [b"Content-Type: message/rfc822"], b"Subject: inner\n" + b"".join(x + b"\n" for x in head) + b"\n" + inside
        return r.choice([
            lambda: ([b"Content-Type: text/plain; charset=utf-8"], ("Hé line %d\n\nmore" % r.randint(0, 99)).encode() * r.randint(1, 5)),
            lambda: ([b'Content-Type: TEXT/HTML;\n charset="iso-8859-1"', b"Content-Transfer-Encoding: quoted-printable"],
                     quopri.encodestring(("<p>caf\xe9 %d</p>\n" % r.randint(0, 99)).encode("latin-1") * 3)),
            lambda: ([b'Content-Type: application/pdf; name="a%d.pdf"' % r.randint(0, 9), b"Content-Transfer-Encoding: base64",
                      b'Content-Disposition: attachment; filename="a b.pdf"'], base64.encodebytes(r.randbytes(r.randint(0, 300)))),
            lambda: ([b"Content-Type: text/plain", b"Content-Transfer-Encoding: Quoted-Printable"], b"a=3Db=\nc =20\nend="),
            lambda: ([b"Content-Type: text/plain"], b"\xe9\xe8 raw"), lambda: ([], b""), lambda: ([], b"no header at all")])()

    def pythons(self, raw: bytes) -> list[tuple]:
        out = []

        def walk(p):
            if p.is_multipart():
                if p.get_content_type() == "message/rfc822":
                    out.append((p.get_content_type(), "", None))
                for q in p.get_payload():
                    walk(q)
            else:
                out.append((p.get_content_type(), p.get_filename() or "", self.plain(p.get_payload(decode=True))))
        walk(email.message_from_bytes(raw, policy=email.policy.compat32))
        return out

    @staticmethod
    def plain(data: bytes) -> bytes:
        return data.replace(b"\r\n", b"\n").rstrip(b"\n")

    def test_two_thousand_emails(self):
        r = random.Random(20261224)
        for n in range(2000):
            head, body = self.part(r, 0)
            raw = b"Subject: x\nFrom: a@b.example\n" + b"".join(x + b"\n" for x in head) + b"\n" + body + (b"\n" if r.random() < .9 else b"")
            if r.random() < .3:
                raw = raw.replace(b"\n", b"\r\n")
            m = message.Mail(message.as_kept(raw))
            mine = [(p.type, p.file_name(), None if p.is_email else self.plain(p.content())) for p in m.leaves]
            self.assertEqual(mine, self.pythons(raw), f"email {n}: {raw!r}")
            m.body(), m.files(), m.text(), m.pictures_shown()


class Read(Test):
    """What is shown and searched."""

    def text(self, body: bytes, kind: str, how: str = "8bit") -> str:
        return message.Mail(mail(text=body, content_type=kind, content_transfer_encoding=how)).text()

    def test_alphabets(self):
        for said, really in (("utf-8", "utf-8"), ("iso-8859-1", "utf-8"), ("us-ascii", "utf-8"), ("us-ascii", "cp1252"), ("windows-1252", "cp1252"), ("nonsense-9", "utf-8")):
            self.assertEqual(self.text("Grüße, 5 €".encode(really), f"text/plain; charset={said}"), "Grüße, 5 €", said)
        for name, words in (("iso-2022-jp", "こんにちは"), ("shift_jis", "こんにちは"), ("gb2312", "你好"), ("koi8-r", "Привет"), ("windows-1251", "Привет"),
                            ("euc-kr", "안녕"), ("big5", "你好"), ("iso-8859-15", "5 €"), ("utf-16", "Grüße"), ("windows-1255", "שלום")):
            self.assertEqual(self.text(words.encode(name), f'text/plain; charset="{name}"'), words, name)
        self.assertEqual(self.text(b"a\xff\xfeb", "text/plain; charset=utf-8"), "aÿþb")
        for name in ("unicode_escape", "unicode-escape", "raw_unicode_escape", "punycode", "idna", "rot13", "hex", "undefined"):    # Python's own, and no alphabets
            self.assertEqual(self.text(rb"a\ud800 \x41-", "text/plain; charset=" + name), r"a\ud800 \x41-", name)

    def test_headers_in_words(self):
        for value, says in (("=?utf-8?Q?Gr=C3=BC=C3=9Fe?=", "Grüße"), ("=?UTF-8?B?R3LDvMOfZQ==?=", "Grüße"), ("=?utf-8?B?R3LD?= =?utf-8?B?vMOfZQ==?=", "Grüße"),
                            ("=?iso-8859-1?q?caf=E9?= at 5", "café at 5"), ("=?utf-8?q?a?= b =?utf-8?q?c?=", "a b c"), ("=?utf-8?q?a_?=\n =?iso-8859-1?q?=E9?=", "a é"),
                            ("=?utf-8*en?q?hi?=", "hi"), ("Grüße bare", "Grüße bare"), ("=?utf-8?Q?broken", "=?utf-8?Q?broken"), ("=?x?z?y?=", "=?x?z?y?=")):
            self.assertEqual(message.Mail(mail(subject=None).replace(b"\n\n", b"\nSubject: " + value.encode() + b"\n\n", 1)).subject, says)

    def test_a_header_line_broken_by_a_server(self):
        m = message.Mail(b"Return-Path: <a@x.example>\nTo: a@x.example,\nb@x.example,\nc@x.example\nSubject: Still here\nFrom: Ann <ann@example.com>\n\nThe text\n")
        self.assertEqual((m.subject, m.people("from"), len(m.people("to")), m.text()), ("Still here", [("Ann", "ann@example.com")], 3, "The text"))
        m = message.Mail(b"Subject: x\nThis is text already\nwithout an empty line\n\nSubject: not this one\n")
        self.assertEqual((m.subject, m.text().splitlines()[0]), ("x", "This is text already"))

    def test_people(self):
        m = message.Mail(mail(**{"from": '"Example, Ann" <ann@example.com>', "to": "bob@example.org, =?utf-8?Q?J=C3=BCrgen?= <j@de.example>, undisclosed-recipients:;",
                                 "cc": "Nobody at all"}))
        self.assertEqual(m.people("from"), [("Example, Ann", "ann@example.com")])
        self.assertEqual(m.people("to"), [("", "bob@example.org"), ("Jürgen", "j@de.example")])
        self.assertEqual(m.people("cc"), [("Nobody at all", "")])
        self.assertEqual(m.people("bcc"), [])

    def test_dates(self):
        got = "from a by b; Sat, 08 Mar 2014 10:00:00 +0100"
        for date, received, says in (("Fri, 07 Mar 2014 14:32:00 +0000", None, 1394202720), ("Fri, 7 Mar 2014 06:32:00 -0800 (PST)", None, 1394202720),
                                     (None, got, 1394269200), ("yesterday", got, 1394269200), ("Thu, 1 Jan 1970 00:00:00 +0000", got, 1394269200),
                                     ("Fri, 07 Mar 2034 14:32:00 +0000", got, 1394269200), (None, None, None), ("Fri, 32 Foo 2014 9:9 +0000", None, None)):
            self.assertEqual(message.Mail(mail(date=date, received=received)).date(), says, (date, received))
        self.assertEqual(message.Mail(mail(date=None)).date(1394202720), 1394202720)
        self.assertEqual(message.separator_date(b"From 1460@xxx Fri Mar 07 14:32:00 +0000 2014"), 1394202720)
        self.assertEqual(message.separator_date(b"From ann@example.com Fri Mar  7 14:32:00 2014"), 1394202720)

    def test_conversations(self):
        first = message.Mail(mail("a", message_id="<1@x>")).thread()
        self.assertEqual(first, message.Mail(mail("b", message_id="<2@x>", in_reply_to="<1@x>")).thread())
        self.assertEqual(first, message.Mail(mail("c", message_id="<3@x>", in_reply_to="<2@x>", references="<1@x>\n <2@x>")).thread())
        self.assertNotEqual(first, message.Mail(mail("d", message_id="<4@x>")).thread())
        self.assertIsNone(message.Mail(mail(message_id=None)).thread())

    def test_names_of_files(self):
        for head, says in ((b'attachment; filename="r\xc3\xa9sum\xc3\xa9.pdf"', "résumé.pdf"), (b"attachment; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf", "résumé.pdf"),
                           (b"attachment; filename*0*=UTF-8''r%C3%A9; filename*1*=sum%C3%A9.pdf", "résumé.pdf"), (b'attachment; filename="=?utf-8?B?csOpc3Vtw6kucGRm?="', "résumé.pdf"),
                           (b'attachment; filename="..\\..\\C:\\a/b/evil.pdf"', "evil.pdf"), (b'attachment; filename="../../etc/passwd"', "passwd"), (b'attachment; filename="a\x00b.pdf"', "a_b.pdf"),
                           (b'attachment; filename="fdp.\xe2\x80\xaeexe"', "fdp._exe"), (b'attachment; filename="..."', "file-1.pdf"), (b"attachment", "file-1.pdf")):
            m = message.Mail(b"Subject: x\nContent-Type: application/pdf\nContent-Disposition: " + head + b"\n\n%PDF-")
            self.assertEqual([f.name for f in m.files()], [says], head)
        self.assertEqual(len(message.clean_name("x" * 400 + ".pdf")), 144)

    def test_the_richer_of_two_versions_is_shown_and_both_are_found(self):
        m = message.Mail(mail(content_type="multipart/alternative; boundary=b", text=b"--b\nContent-Type: text/plain\n\nplain words\n--b\nContent-Type: text/html\n\n<p>rich <b>words</b></p>\n--b--"))
        self.assertEqual([x[0] for x in m.body()], ["html"])
        self.assertEqual(m.files(), [])
        self.assertIn("plain words", m.text())

    def test_the_words_of_a_page(self):
        for page, says in (("<p>one</p><p>two</p>", "one\n\ntwo"), ("a<br>b", "a\nb"), ("<style>p{x}</style><script>evil()</script>seen<!-- not -->", "seen"),
                           ("caf&eacute; &lt;3 &#8364;", "café <3 €"), ("<td>a</td><td>b</td>", "a b"), ("1 < 2 and 3 > 2", "1 < 2 and 3 > 2"), ("<p>never closed", "never closed"), ("<style>all", "")):
            self.assertEqual(re.sub(r"\s*\n\s*", "\n", message.text_from_html(page)), re.sub(r"\n+", "\n", says), page)

    def test_small_pictures_in_the_text_are_no_attachments(self):
        page = (b'--b\nContent-Type: text/html\n\n<img src="cid:Logo@x"> <img src=cid:photo%40x>\n--b\nContent-Type: image/png; name=logo.png\nContent-ID: <logo@x>\n'
                b"Content-Transfer-Encoding: base64\n\n" + base64.encodebytes(b"p" * 500) + b"\n--b\nContent-Type: image/jpeg; name=photo.jpg\nContent-ID: <photo@x>\n"
                b"Content-Transfer-Encoding: base64\n\n" + base64.encodebytes(b"q" * 90_000) + b"\n--b\nContent-Type: image/png; name=other.png\nContent-ID: <other@x>\n\nx\n--b--")
        m = message.Mail(mail(content_type="multipart/related; boundary=b", text=page))
        self.assertEqual(m.pictures_in_text(), {1, 2})
        self.assertEqual([f.name for f in m.files()], ["photo.jpg", "other.png"])

    def test_an_email_in_an_email(self):
        inner = with_file("Inner", "in.txt", "text/plain", b"deep")
        for how, body in ((None, inner), ("base64", base64.encodebytes(inner))):
            m = message.Mail(mail("Outer", b"--o\n\nsee below\n--o\nContent-Type: message/rfc822\n" + (b"Content-Transfer-Encoding: base64\n" if how else b"") + b"\n" + body + b"\n--o--",
                                  content_type="multipart/mixed; boundary=o"))
            self.assertEqual([x[0] for x in m.body()], ["text", "email"], how)
            self.assertEqual([f.name for f in m.files()], ["Inner.eml", "in.txt"], how)
            self.assertIn("See the file", m.text())

    def test_faulty_base64(self):
        whole = base64.b64encode(b"The quick brown fox jumps")
        for made, says in ((whole, b"The quick brown fox jumps"), (whole[:-4], b"The quick brown fox jum"[:21]), (b"\n".join([whole[:8], b"", whole[8:]]), b"The quick brown fox jumps"),
                           (whole + b"\n\n-- \nSent by a list, see http://x.example", b"The quick brown fox jumps"), (b"!!" + whole, b"The quick brown fox jumps"), (b"", b""), (b"=", b""), (b"A", b"")):
            self.assertEqual(message.from_base64(made)[:len(says)], says, made)

    def test_joined_lines(self):
        for kind, text, says in (("", "one \ntwo\n> three \n> four\n-- \nAnn\n", "one two\n> three four\n-- \nAnn"), ("", " From here \n on\n\n>> a \n> b", "From here on\n\n>> a \n> b"),
                                 ("; delsp=yes", "con \nnected \nwords", "connectedwords")):
            self.assertEqual(message.Mail(mail(content_type="text/plain; format=flowed" + kind, text=text)).text(), says)

    def test_long_header_lines(self):
        """To thousands of people, each on a line of its own, and what comes after is still part of the header."""
        raw = mail(to=",\n ".join(f"P{n} <p{n}@example.com>" for n in range(9000)), subject="After it", content_type="text/html", text="<p>seen</p>")
        m = message.Mail(raw)
        self.assertEqual((m.subject, m.text(), len(m.people("to"))), ("After it", "seen", 2000))
        m = message.Mail(b"".join(b"X-%d: y\n" % n for n in range(message.MOST_FIELDS)) + b"Subject: too late\n\nthe text\n")
        self.assertEqual((m.subject, m.text()), ("", "Subject: too late\n\nthe text"))      # no header is that long: the rest is shown as text

    def test_uuencoded(self):
        data = bytes(range(256)) * 3
        lines = b"".join(binascii.b2a_uu(data[at:at + 45]) for at in range(0, len(data), 45))
        for end in (b"\n", b"\r\n"):
            self.assertEqual(message._from_uu(b"words before\nbegin 644 a.bin\n".replace(b"\n", end) + lines.replace(b"\n", end) + b"`\nend\nwords after".replace(b"\n", end)), data)


ODD = {                                                              # each of these once stopped a whole import
    "half a letter in the subject": mail("=?utf-7?Q?a+2AA-b?="), "half a letter in a name": mail(**{"from": "=?utf-7?Q?a+2AA-b?= <a@example.com>"}),
    "half a letter in the text": mail(content_type="text/plain; charset=utf-7", text="a+2AA-b\n"), "half a letter in a file's name": with_file("x", "=?utf-7?Q?a+2AA-b?=", "text/plain", b"x"),
    "a letter with a number of 5,000 digits": mail(content_type="text/html", text="<p>&#" + "9" * 5000 + ";</p>\n"), "2,000 brackets in a name": mail(**{"from": "(" * 2000 + " <a@example.com>"}),
    "2,000 groups in groups": mail(to="g:" * 2000 + ";"), "brackets in the type": mail(content_type="text/plain; charset=" + "(" * 3000), "no header at all": b"just a note to myself\n",
    "a million parts": mail(content_type="multipart/mixed; boundary=b", text="--b\n\n" * 1_000_000)}


class Awkward(Test):
    """However strange an email is, it is read in a time that goes with its length."""

    def test_whatever_is_read_can_be_written_down(self):
        for what, raw in ODD.items():
            with self.subTest(what), within(1):
                m = message.opened(message.as_kept(raw))
                self.assertIs(type(m), message.Mail)
                for x in (m.subject, m.text(), *(y for name in ("from", "to") for pair in m.people(name) for y in pair), *(f.name for f in m.files())):
                    x.encode()

    def test_an_email_that_cannot_be_taken_apart_is_shown_as_it_is(self):
        real, message.Mail.thread = message.Mail.thread, lambda self: 1 / 0
        try:
            m = message.opened(LETTER)
        finally:
            message.Mail.thread = real
        self.assertIs(type(m), message.Raw)
        self.assertIn("Subject: About the van", m.text())

    def test_a_large_text_is_read_up_to_a_limit(self):
        m = message.Mail(mail(content_type="text/html", text=b"<p>Hello &amp; world</p>\n" * 1_500_000))
        self.assertLess(len(m.text(1_000_000)), 1_100_000)
        self.assertLessEqual(len(m.leaves[0].text()), message.MOST_READ)

    def test_nothing_holds_on_to_an_email_that_is_done_with(self):
        gc.disable()
        try:
            raw = with_file("x", "a.bin", "application/octet-stream", bytes(3_000_000))
            tracemalloc.start()
            for _ in range(5):
                m = message.opened(message.as_kept(raw))
                m.text(), show.page(m, "/x")
                del m
            self.assertLess(tracemalloc.get_traced_memory()[0], 2_000_000)
        finally:
            tracemalloc.stop()
            gc.enable()

    def test_it_does_not_take_long(self):
        for what, raw in {
            "a million brackets": mail(content_type="text/html", text="<" * 1_000_000), "comments never closed": mail(content_type="text/html", text="<!--" * 300_000),
            "styles never closed": mail(content_type="text/html", text="<style>" * 200_000), "one header line of 3 MB": b"Subject: " + b"a " * 1_500_000 + b"\n\nx",
            "200,000 header lines": b"".join(b"X-%d: y\n" % n for n in range(200_000)) + b"\nx", "encoded words": b"Subject: " + b"=?utf-8?q?a?= " * 50_000 + b"\n\nx",
            "100,000 receivers": mail(to=", ".join(f"P{n} <p{n}@x.example>" for n in range(100_000))), "brackets in receivers": mail(to="<" * 100_000), "quotes in receivers": mail(to='"' * 100_001),
            "lines that look like a boundary": mail(content_type="multipart/mixed; boundary=b", text="--bb\n" * 200_000), "50,000 parts": mail(content_type="multipart/mixed; boundary=b", text="--b\n\nx\n" * 50_000),
            "300 emails in emails": b"Content-Type: message/rfc822\n\n" * 300 + mail(), "300 parts in parts": b"".join(b'Content-Type: multipart/mixed; boundary="%d"\n\n--%d\n' % (n, n) for n in range(300)) + b"\nx",
            "the same boundary all the way down": b"Content-Type: multipart/mixed; boundary=b\n\n--b\n" * 500 + b"\nx", "base64 ends": mail(content_type="image/png", content_transfer_encoding="base64", text="QQ==\n" * 200_000),
            "a million quote marks": mail(text=">" * 1_000_000 + "From x"), "From lines": mail(text=">From a\n" * 200_000),
            "a million flowed lines": mail(content_type="text/plain; format=flowed", text="a \n" * 1_000_000), "a million blanks in a type": mail(content_type="text/plain" + ";" * 1_000_000),
            "100,000 parameters": mail(content_type="text/plain" + "".join(f"; a{n}=b" for n in range(100_000))), "a type folded a million times": mail(content_type="text/plain;" + "\n a=b;" * 1_000_000),
            "an unended base64 of ends": mail(content_type="image/png", content_transfer_encoding="base64", text="A=" * 300_000), "blank lines": mail(content_type="text/html", text="x" + "\n \t" * 1_000_000 + "x"),
        }.items():
            with self.subTest(what), within(2):
                kept = message.as_kept(raw, True)
                message.identity(kept)
                m = message.Mail(kept)
                m.subject, m.date(), m.people("to"), m.thread(), m.text(), m.body(), m.files(), m.pictures_shown()


if __name__ == "__main__":
    unittest.main()
