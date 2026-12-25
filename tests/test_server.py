"""The page as a browser gets it: who may see what, and whether it keeps running."""

import contextlib
import http.client
import json
import os
import re
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
import unittest
import urllib.parse

from support import BOX, ROOT, Place, Test, google, mail, mbox, with_file, within, zipped

from archive import message, server, settings, store

WORD, OTHER = "made up for a test", "another one, also made up"


def until(what, seconds: float = 40):
    """Waits until something is so, and returns it."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = what()
        if found:
            return found
        time.sleep(0.03)
    raise AssertionError(f"waited {seconds} s in vain")


class Serving:
    """The server as a program of its own, on the folders of a place."""

    def __init__(self, place: Place, every: float = 0.1, first: str = ""):
        """`first`: what the program does before it starts serving."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.place, self.cookie = place, ""
        self.log = os.path.join(place.root, f"log {self.port}")
        with open(self.log, "w") as f:
            self.program = subprocess.Popen([sys.executable, "-c", f"from archive import message, server, show\n{first}\nserver.main()"], env=place.env | {"ARCHIVE_PORT": str(self.port), "ARCHIVE_EVERY": str(every)}, stderr=f, stdout=f, cwd=ROOT)
        until(self._answers)

    def _answers(self) -> bool:
        assert self.program.poll() is None, self.said()
        with contextlib.suppress(OSError):
            return self.ask("/healthz")[0] == 200

    def said(self) -> str:
        with open(self.log) as f:
            return f.read()

    def ask(self, path: str, body=None, method: str = "", cookie: str | None = None, **headers):
        """Status, header lines and content. A dictionary as body is sent as JSON."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {k.replace("_", "-"): v for k, v in headers.items()}
        if isinstance(body, dict):
            body, headers = json.dumps(body), {"Content-Type": "application/json"} | headers
        cookie = self.cookie if cookie is None else cookie
        if cookie:
            headers["Cookie"] = cookie
        try:
            c.request(method or ("GET" if body is None else "POST"), path, body, headers)
            r = c.getresponse()
            return r.status, r.headers, r.read()
        finally:
            c.close()

    def json(self, path: str, body=None, **more) -> dict:
        status, _, data = self.ask(path, body, **more)
        assert status == 200, (path, status, data[:300])
        return json.loads(data)

    def sign_in(self) -> "Serving":
        first = self.json("/api/state")["first"]
        status, headers, data = self.ask("/api/password" if first else "/api/sign-in", {"new": WORD} if first else {"password": WORD})
        assert status == 200, data
        self.cookie = headers["Set-Cookie"].split(";")[0]
        until(lambda: self.ask("/api/list")[0] == 200)               # the index is made at the first start
        return self

    def mails(self, q: str = "", **more) -> list[dict]:
        return self.json("/api/list?" + urllib.parse.urlencode({"q": q} | more))["mails"]

    def has_read(self, many: int) -> dict:
        """Waits until so many exports have been read."""
        return until(lambda: (lambda s: len(s["done"]) == many and s)(self.json("/api/imports")))

    def stop(self, how: int = signal.SIGTERM) -> float:
        began = time.monotonic()
        if self.program.poll() is None:
            self.program.send_signal(how)
            self.program.wait(timeout=30)
        return time.monotonic() - began


class Served(Test):
    def serve(self, place: Place, **more) -> Serving:
        s = Serving(place, **more)
        self.addCleanup(s.stop)
        return s


SVG, JPG = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>', b"\xff\xd8\xff" + bytes(range(256)) * 40


class Answers(Served):
    """One server with a few emails, that all these tests ask."""

    @classmethod
    def setUpClass(cls):
        cls.p = Place()
        parts = b"".join(b"--b\nContent-Type: %s\nContent-ID: <%d@x>\n%s\n%s\n" % (k, n, h, d) for n, (k, h, d) in enumerate((
            (b"text/html; charset=utf-8", b"", '<p>Grüße</p><img src="cid:1@x"><img src="https://far.example/a.png"><script>alert(1)</script>'.encode()),
            (b"image/jpeg; name=a.jpg", b"Content-Transfer-Encoding: base64\n", message.binascii.b2a_base64(JPG)), (b"text/html; name=page.html", b"Content-Disposition: attachment\n", b"<script>alert(1)</script>"),
            (b"image/svg+xml; name=a.svg", b"", SVG), (b"text/plain; charset=cp1252; name=notes.txt", b"Content-Disposition: attachment\n", "Größe".encode("cp1252")),
            (b"application/pdf; name=a.pdf", b"", b"%PDF-1.4 x"), (b"application/octet-stream; name*=utf-8''%22%0D%0ASet-Cookie%3A%20x%3Dy%20%E5%A4%8F.bin", b"", b"\0\1\2"))))
        cls.mails = [("Inbox", mail("Everything", parts + b"--b--", mime_version="1.0", content_type="multipart/mixed; boundary=b")), ("Work", mail("Other", "plain words\n", message_id="<o@x>")),
                     ("Work", mail("Re: Other", "an answer\n", in_reply_to="<o@x>", date="Sat, 08 Mar 2014 10:00:00 +0000"))]
        cls.p.put("ann/all.mbox", google(*cls.mails))
        cls.p.take_in()
        cls.s = Serving(cls.p).sign_in()
        cls.id = {m["subject"]: m["id"] for m in cls.s.mails()}
        cls.one = f"/api/mail/{cls.id['Everything']}"

    @classmethod
    def tearDownClass(cls):
        cls.s.stop()
        cls.p.close()

    # ---- who may see what

    def test_every_address_needs_a_sign_in(self):
        examples = {"/api/state": 200, "/api/sign-out": 200, "/api/sign-in": 415, "/api/password": 401, "/api/list": 401, "/api/years": 401, "/api/files": 401, "/api/files/1/mails": 401, "/api/mail/1": 401, "/api/mail/1/page": 401,
                    "/api/mail/1/part/0/x": 401, "/api/mail/1/original": 401, "/api/imports": 401, "/api/imports/1/list": 401, "/api/read-again": 401}
        for what, pattern, _ in server.ROUTES:
            path, says = next(x for x in examples.items() if pattern.fullmatch(x[0]))
            for cookie in ("x=y", "email_archive=", "email_archive=9999999999.aa.", "email_archive=9999999999.aa." + "0" * 64, "email_archive=\xb2.\xb2.\xb2", self.s.cookie[:-1] + ("0" if self.s.cookie[-1] != "0" else "1"), self.s.cookie.replace("=", "=1"),
                           "other" + self.s.cookie):
                status, _, data = self.s.ask(path, None if what == "GET" else b"" if path == "/api/sign-in" else {}, cookie=cookie)
                self.assertEqual(status, says, (path, cookie))
                self.assertNotIn(b"Everything", data)
            self.assertEqual(self.s.ask(path, None if what == "POST" else {})[0], 404)
        self.assertEqual(json.loads(self.s.ask("/api/state", cookie="x=y")[2]).keys(), {"signed_in", "first", "version"})
        self.assertEqual(self.s.json("/healthz", cookie="x=y").keys(), {"ok", "version"})

    def test_a_cookie_of_another_time_or_another_secret(self):
        other = settings.Settings(self.p.root, self.p.mail)          # its settings are in another folder
        other.choose(WORD)
        self.assertGreater(other.signed_in(other.cookie()), 0)
        self.assertEqual(self.s.ask("/api/list", cookie=f"{settings.COOKIE}={other.cookie()}")[0], 401)
        text = f"{int(time.time()) - 5}.aa"
        self.assertEqual(other.signed_in(f"{text}.{other._sign(text)}"), 0)

    def test_what_other_sites_could_send(self):
        for body, kind, says in (("password=x", "application/x-www-form-urlencoded", 415), ('{"password":"x"}', "text/plain", 415), ("{}", "", 415), ("[1]", "application/json", 400), ("{", "application/json", 400), ("\xff", "application/json", 400),
                                 (json.dumps({"password": "x" * 20_000}), "application/json", 413), ('{"password": 5}', "application/json", 403), ('{"password": null}', "application/json", 403)):
            self.assertIn(self.s.ask("/api/sign-in", body.encode("latin-1"), Content_Type=kind)[0], (says, 429 if says == 403 else says), (body[:30], kind))
        self.assertEqual(self.s.ask("/api/sign-in", b"2\r\n{}\r\n0\r\n\r\n", Content_Type="application/json", Transfer_Encoding="chunked")[0], 413)

    def raw(self, sent: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.s.port), timeout=20) as c:
            c.sendall(sent)
            c.shutdown(socket.SHUT_WR)
            out = b""
            while more := c.recv(65536):
                out += more
        return out

    def test_addresses_that_lead_out(self):
        secret = b"password"
        for path in ("/../settings.json", "/%2e%2e/settings.json", "//etc/passwd", "/settings.json", "/page/app.js", "/app.js/../../store.py", "/api/mail/1/part/0/../../../../x", "/api/../settings.json", "/index.db", "/\\..\\x", "/..", "/api/imports/1/../list", "/%00", "/app.js%00"):
            answer = self.raw(b"GET " + path.encode() + b" HTTP/1.1\r\nHost: x\r\nConnection: close\r\nCookie: " + self.s.cookie.encode() + b"\r\n\r\n")
            self.assertRegex(answer[:12], rb"HTTP/1.1 (404|400)", path)
            self.assertNotIn(secret, answer)

    def test_nonsense_gets_an_answer(self):
        for line in (b"GET //[ HTTP/1.1", b"GET /api/list?" + b"&".join(b"a%d=1" % n for n in range(50)) + b" HTTP/1.1", b"GET /api/list?q=%ff%fe%00&label=x&year=\xff&date=9999999999999999999&id=-1 HTTP/1.1", b"GET / HTTP/1.1", b"BREW / HTTP/1.1", b"GET", b"\0\0\0", b"GET /" + b"x" * 70_000 + b" HTTP/1.1"):
            self.raw(line + b"\r\nHost: x\r\nConnection: close\r\nCookie: " + self.s.cookie.encode() + b"\r\n\r\n")
        self.assertEqual(self.s.ask("/api/list?" + "&".join(f"a{n}=1" for n in range(50)))[0], 400)
        self.assertEqual(len(self.s.mails(label="x", year="x", date="x", id="x", minutes="9999999")), 3)
        self.assertEqual(self.s.ask("/healthz")[0], 200)

    # ---- what they see

    def test_the_page_itself(self):
        status, headers, data = self.s.ask("/", cookie="x=y")
        self.assertEqual((status, headers["Content-Type"], headers["Content-Security-Policy"]), (200, "text/html; charset=utf-8", server.PAGE_POLICY))
        self.assertNotRegex(data.decode(), r"(?i)<script(?![^>]* src=)|\son\w+=|style=|https?://(?!www\.w3\.org)")       # nothing in the page itself, and nothing from elsewhere
        for name in re.findall(r'(?:src|href)="(/[^"]+)"', data.decode()):
            status, headers, data = self.s.ask(name, cookie="x=y")
            self.assertEqual((status, headers["Cache-Control"], headers["X-Content-Type-Options"]), (200, "no-cache", "nosniff"), name)
            self.assertEqual(self.s.ask(name, If_None_Match=headers["ETag"])[0::2], (304, b""))
            self.assertEqual(self.s.ask(name, method="HEAD")[2], b"")

    def test_an_email(self):
        m = self.s.json(self.one)
        self.assertEqual((m["subject"], m["from"], m["to"], m["labels"][0]["account"], [x["name"] for x in m["labels"]]), ("Everything", [["Ann Example", "ann@example.com"]], [["Bob Example", "bob@example.org"]], "ann", ["", "Inbox"]))
        self.assertEqual([(f["name"], f["kind"], f["opens"]) for f in m["files"]], [("page.html", "document", False), ("a.svg", "picture", False), ("notes.txt", "document", True), ("a.pdf", "pdf", True), ("_ Set-Cookie_ x=y 夏.bin", "other", False)])
        self.assertEqual([x["subject"] for x in self.s.json(f"/api/mail/{self.id['Other']}")["thread"]], ["Re: Other"])

    def test_its_page(self):
        for query, policy, far in (("", server.show.POLICY, False), ("?pictures=1", server.show.POLICY_WITH_PICTURES, True)):
            _, headers, data = self.s.ask(self.one + "/page" + query)
            self.assertEqual((headers["Content-Security-Policy"], headers["Referrer-Policy"], headers["Cache-Control"]), (policy, "no-referrer", "no-store"))
            self.assertEqual((b"far.example" in data, b"<script" in data, "Grüße".encode() in data, b"/part/1/picture" in data), (far, False, True, True))
        for policy in (server.show.POLICY, server.show.POLICY_WITH_PICTURES):
            self.assertTrue(policy.startswith("sandbox "))
            self.assertNotIn("allow-scripts", policy)
            self.assertIn("default-src 'none'", policy)
            self.assertNotIn("script-src", policy)

    def test_its_parts(self):
        for n, kind, how, data in ((1, "image/jpeg", "inline", JPG), (2, "application/octet-stream", "attachment", b"<script>alert(1)</script>"), (3, "application/octet-stream", "attachment", SVG), (4, "text/plain; charset=utf-8", "inline", "Größe".encode()),
                                   (5, "application/pdf", "inline", b"%PDF-1.4 x"), (6, "application/octet-stream", "attachment", b"\0\1\2"), (0, "application/octet-stream", "attachment", None)):
            status, headers, got = self.s.ask(f"{self.one}/part/{n}/name")
            self.assertEqual((status, headers["Content-Type"], headers["Content-Disposition"].split(";")[0], headers["X-Content-Type-Options"]), (200, kind, how, "nosniff"), n)
            self.assertIsNone(headers["Set-Cookie"])
            self.assertIn("sandbox" if n != 5 else "frame-ancestors", headers["Content-Security-Policy"])
            if data is not None:
                self.assertEqual(got, data, n)
            _, headers, got = self.s.ask(f"{self.one}/part/{n}/name?save=1")
            self.assertEqual((headers["Content-Type"], headers["Content-Disposition"].split(";")[0]), ("application/octet-stream", "attachment"))
            if n not in (0, 4):
                self.assertEqual(got, data, n)
        self.assertEqual(self.s.ask(f"{self.one}/part/4/x?save=1")[2], "Größe".encode("cp1252"))                              # saved: as it came
        self.assertEqual(self.s.ask(f"{self.one}/part/6/x")[1]["Content-Disposition"], "attachment; filename=\"_ Set-Cookie_ x_y _.bin\"; filename*=UTF-8''_%20Set-Cookie_%20x%3Dy%20%E5%A4%8F.bin")
        self.assertEqual([self.s.ask(f"{self.one}/part/{n}/x")[0] for n in ("7", "9999", "-1", "x")], [404] * 4)

    def test_the_original(self):
        _, headers, data = self.s.ask(self.one + "/original")
        with open(os.path.join(self.p.mail, self.s.json(self.one)["path"]), "rb") as f:
            self.assertEqual(data, f.read())
        self.assertEqual(data.replace(b"\r\n", b"\n").rstrip(), message.as_kept(self.mails[0][1]).rstrip())
        self.assertRegex(headers["Content-Disposition"], r'attachment; filename="2014-03-07_1432_everything_[0-9a-f]{12}\.eml"')

    def test_lists(self):
        (done,) = self.s.json("/api/imports")["done"]
        _, headers, data = self.s.ask(f"/api/imports/{done['id']}/list")
        self.assertIn("all", headers["Content-Disposition"])
        self.assertEqual(data.count(b"\n"), 4)
        self.assertEqual(self.s.json("/api/years"), {"years": [["2014", 3]]})
        self.assertEqual({f["name"]: f["mails"] for f in self.s.json("/api/files")["files"]}["a.pdf"], 1)
        self.assertEqual([self.s.ask(x)[0] for x in ("/api/imports/99/list", "/api/mail/99", "/api/mail/99/page", "/api/mail/99/original")], [404] * 4)

    def test_an_email_whose_page_cannot_be_made(self):
        """Then its plain text is shown."""
        p = self.place()
        p.put("ann/a.mbox", mbox(mail("Fine"), mail("Odd", "the words in it\n")))
        s = self.serve(p, first="real = show.page\nshow.page = lambda m, *how: 1 / 0 if m.subject == 'Odd' else real(m, *how)").sign_in()
        s.has_read(1)
        for subject in ("Fine", "Odd"):
            (m,) = s.mails(f"subject:{subject}")
            status, headers, data = s.ask(f"/api/mail/{m['id']}/page")
            self.assertEqual((status, headers["Content-Security-Policy"].startswith("sandbox")), (200, True))
        self.assertIn(b"the words in it", data)
        self.assertIn("the page of an email could not be made", s.said())

    def test_connections_on_which_nothing_is_asked_make_room(self):
        """Browsers keep some open for later, and somebody could hold them all."""
        s = self.serve(self.place()).sign_in()
        held = []
        for n in range(server.MOST_AT_ONCE + 30):
            c = socket.create_connection(("127.0.0.1", s.port), timeout=30)
            self.addCleanup(c.close)
            c.sendall((b"", b"GET / HTTP/1.1\r\nX: ", b"GET /healthz HTTP/1.1\r\n\r\n", b"POST /api/sign-in HTTP/1.1\r\nContent-Type: application/json\r\nContent-Length: 99\r\n\r\n{")[n % 4])
            held.append(c)
        with within(0.2):
            for _ in range(5):
                self.assertEqual(s.ask("/api/state")[0], 200)

    def test_an_email_whose_file_is_gone(self):
        path = self.s.json(f"/api/mail/{self.id['Other']}")["path"]
        full = os.path.join(self.p.mail, path)
        os.rename(full, full + ".away")
        self.addCleanup(os.rename, full + ".away", full)
        for _ in range(2):
            mails = [self.s.ask(f"/api/mail/{self.id[x]}")[0] for x in ("Re: Other", "Everything")]
            self.assertEqual(mails, [200, 200])

    def test_what_the_log_says(self):
        self.s.mails("a secret word")
        self.assertNotIn("secret word", self.s.said())
        self.assertNotIn("Everything", self.s.said())


class Signing(Served):
    def test_from_the_first_password_to_a_forgotten_one(self):
        p = self.place()
        s = self.serve(p)
        self.assertEqual(s.json("/api/state"), {"signed_in": False, "first": True, "version": server.VERSION})
        self.assertEqual(s.ask("/api/sign-in", {"password": ""})[0], 409)
        for bad in ("short", "", "x" * 300, None, 5, ["x" * 9]):
            self.assertEqual(s.ask("/api/password", {"new": bad})[0], 400)
        self.assertEqual(s.ask("/api/list")[0], 401)
        status, headers, _ = s.ask("/api/password", {"new": WORD})
        self.assertEqual(status, 200)
        self.assertRegex(headers["Set-Cookie"], r"^email_archive=\d+\.[0-9a-f]+\.[0-9a-f]{64}; Path=/; HttpOnly; SameSite=Strict; Max-Age=7776000$")
        first = headers["Set-Cookie"].split(";")[0]
        until(lambda: s.ask("/api/imports", cookie=first)[0] == 200)
        self.assertEqual(s.ask("/api/password", {"new": OTHER})[0], 401)                             # there is one now
        self.assertEqual(s.ask("/api/password", {"new": OTHER, "old": "x"}, cookie=first)[0], 403)
        self.assertEqual(s.ask("/api/password", {"new": "x", "old": WORD}, cookie=first)[0], 400)
        status, headers, _ = s.ask("/api/password", {"new": OTHER, "old": WORD}, cookie=first)
        second = headers["Set-Cookie"].split(";")[0]
        self.assertEqual((status, s.ask("/api/imports", cookie=first)[0], s.ask("/api/imports", cookie=second)[0]), (200, 401, 200))     # a new password signs everybody out
        with open(os.path.join(p.index, "settings.json"), encoding="utf-8") as f:
            kept = f.read()
        self.assertNotIn(OTHER, kept)
        self.assertEqual(os.stat(os.path.join(p.index, "settings.json")).st_mode & 0o777, 0o600)
        self.assertNotIn(WORD, s.said())
        s.stop()
        s = self.serve(p)                                            # started again, everybody is still signed in
        self.assertEqual(s.ask("/api/imports", cookie=second)[0], 200)
        os.mkdir(os.path.join(p.mail, settings.RESET))
        self.assertTrue(until(lambda: json.loads(s.ask("/api/state", cookie=second)[2]).get("first")))
        self.assertFalse(os.path.exists(os.path.join(p.mail, settings.RESET)))
        self.assertEqual((s.ask("/api/imports", cookie=second)[0], s.ask("/api/password", {"new": WORD})[0]), (401, 200))
        self.assertFalse(s.json("/api/state")["first"])

    def test_wrong_ones_have_to_wait(self):
        s = self.serve(self.place()).sign_in()
        self.assertEqual([s.ask("/api/sign-in", {"password": f"wrong {n}"})[0] for n in range(5)], [403] * 5)
        status, _, data = s.ask("/api/sign-in", {"password": WORD})
        self.assertEqual((status, json.loads(data)["wait"]), (429, 1))
        self.assertEqual(s.ask("/api/imports")[0], 200)              # who is signed in is not bothered
        time.sleep(1.05)
        self.assertEqual((s.ask("/api/sign-in", {"password": WORD})[0], s.ask("/api/sign-in", {"password": "wrong"})[0]), (200, 403))

    def test_guesses_side_by_side_are_no_faster(self):
        s = self.serve(self.place()).sign_in()
        some = [threading.Thread(target=s.ask, args=("/api/sign-in", {"password": f"wrong {n}"})) for n in range(20)]
        for t in some:
            t.start()
        for t in some:
            t.join()
        self.assertEqual(s.ask("/api/sign-in", {"password": WORD})[0], 429)

    def test_somebody_else_was_first(self):
        s = self.serve(self.place())
        got = []
        some = [threading.Thread(target=lambda n=n: got.append(s.ask("/api/password", {"new": f"made up number {n}"})[0])) for n in range(6)]
        for t in some:
            t.start()
        for t in some:
            t.join()
        self.assertEqual(got.count(200), 1, got)

    def test_a_file_named_reset_password_does_nothing(self):
        p = self.place()
        s = self.serve(p).sign_in()
        with open(os.path.join(p.mail, settings.RESET), "w"):
            pass
        self.assertTrue(s.json("/api/state")["signed_in"])


class Watching(Served):
    def test_exports_are_read_by_themselves(self):
        p = self.place()
        s = self.serve(p).sign_in()
        self.assertEqual((s.mails(), s.json("/api/imports")["done"], s.json("/api/state")["look"]), ([], [], False))
        p.put("ann/a.mbox", mbox(mail("One"), mail("Two")))
        stray = p.put("stray.zip", b"x")
        done = s.has_read(1)["done"][0]
        self.assertEqual((done["new"], done["name"] if "name" in done else done["export"]), (2, "a.mbox"))
        self.assertEqual({m["subject"] for m in s.mails()}, {"One", "Two"})
        self.assertEqual(s.json("/api/imports")["outside"], ["stray.zip"])
        state = s.json("/api/state")
        self.assertEqual((state["mails"], state["accounts"][0]["name"]), (2, "ann"))
        until(lambda: s.json("/api/state")["look"])
        os.unlink(stray)
        until(lambda: not s.json("/api/state")["look"])              # the folders say "look here" only as long as there is something to see to

    def test_an_export_still_being_copied_is_left_alone(self):
        p = self.place()
        s = self.serve(p, every=0.5).sign_in()
        full = p.put("ann/a.mbox", mbox(mail("One")))
        for n in range(12):
            with open(full, "ab") as f:
                f.write(mbox(mail(f"Later {n}")))
            time.sleep(0.15)
            self.assertEqual(s.json("/api/imports")["done"], [])
        self.assertEqual(s.has_read(1)["done"][0]["new"], 13)

    def test_read_again_mends_a_file(self):
        p = self.place()
        p.put("ann/a.mbox", mbox(mail("One")))
        s = self.serve(p).sign_in()
        done = s.has_read(1)["done"][0]
        (path,) = p.files()
        os.unlink(os.path.join(p.mail, path))
        s.json("/api/read-again", {"mark": done["mark"]})
        until(lambda: p.files())
        self.assertEqual(s.has_read(2)["done"][0]["held"], 1)

    def test_an_index_that_is_gone_or_damaged_is_made_again(self):
        p = self.place()
        p.put("ann/a.mbox", mbox(*(mail(f"Number {n}", "words and more words\n" * 30) for n in range(300))))
        s = self.serve(p).sign_in()
        s.has_read(1)
        for harm in ("gone", "damaged"):
            if harm == "gone":
                store.forget_index(p.index)
            else:
                with open(store.index_file(p.index), "r+b") as f:
                    size = f.seek(0, 2)
                    for at in range(4096, size, 4096):
                        f.seek(at)
                        f.write(b"\xff" * 2000)

            def all_there():
                if store.state(p.index) != "ready":
                    return False
                status, _, data = s.ask("/api/list?q=words")
                return status == 200 and json.loads(data)["total"] == 300 and s.ask(f"/api/mail/{json.loads(data)['mails'][7]['id']}")[0] == 200
            until(all_there)
            self.assertEqual(s.ask("/api/imports")[0], 200, harm)    # nobody was signed out
            self.assertEqual(len(p.files()), 300)


class Trouble(Served):
    def test_a_damaged_export_is_told_and_can_be_tried_again(self):
        p = self.place()
        whole = zipped({BOX: google(mail("One"))})
        p.put("ann/a.zip", whole[:-20])
        s = self.serve(p).sign_in()
        self.assertIn("damaged", s.has_read(1)["done"][0]["fault"])
        self.assertEqual(s.mails(), [])
        p.put("bob/b.zip", whole)
        s.has_read(2)
        until(lambda: s.json("/api/state")["look"])                  # another account's good one does not settle it
        p.put("ann/a.zip", whole)
        self.assertNotIn("fault", s.has_read(3)["done"][0])
        until(lambda: not s.json("/api/state")["look"])
        self.assertEqual([m["subject"] for m in s.mails()], ["One"])
        p.put("ann/takeout-20250101T000000Z-002.zip", whole)
        self.assertEqual(s.has_read(4)["done"][0]["notes"][0], "Part 1 of this export is not there")
        until(lambda: s.json("/api/state")["look"])

    def test_an_export_without_emails_is_something_to_look_at(self):
        """As long as it lies there."""
        p = self.place()
        p.put("ann/a.mbox", mbox(mail("One")))
        s = self.serve(p).sign_in()
        s.has_read(1)
        self.assertFalse(s.json("/api/state")["look"])
        for n, (name, data) in enumerate({"takeout-20250101T000000Z-001.zip": zipped({"Takeout/Drive/a.txt": b"x"}), "Outlook.pst": b"!BDN"}.items()):
            full = p.put(f"ann/{name}", data)
            done = s.has_read(2 + n)["done"][0]
            self.assertEqual((done["read"], done["files"], done["size"], done["there"], len(done["notes"])), (0, 1, len(data), True, n))
            until(lambda: s.json("/api/state")["look"])
            os.unlink(full)
            until(lambda: not s.json("/api/state")["look"])

    @unittest.skipUnless(os.getuid(), "root may write anywhere")
    def test_an_import_that_fails_again_and_again_says_why(self):
        p = self.place()
        os.mkdir(os.path.join(p.mail, "ann"), 0o555)
        p.put("ann/a.mbox", mbox(mail("One")))
        s = self.serve(p, every=0.05).sign_in()
        (w,) = until(lambda: [w for w in s.json("/api/imports")["waiting"] if w["why"] == "failed"])
        self.assertIn("may not be written", w["reason"])
        self.assertTrue(s.json("/api/state")["look"])
        os.chmod(os.path.join(p.mail, "ann"), 0o755)
        time.sleep(0.5)
        self.assertEqual(s.mails(), [])                              # it does not try for ever
        self.assertEqual(s.ask("/api/read-again", {"mark": "x"})[0], 400)
        s.json("/api/read-again", {"mark": w["mark"]})
        s.has_read(1)
        self.assertEqual((s.json("/api/imports")["waiting"], len(s.mails())), ([], 1))

    def test_folders_that_are_not_right_are_told(self):
        p = self.place()
        s = self.serve(p).sign_in()
        os.rename(p.exports, p.exports + " away")
        self.assertIn("EmailArchive/exports", until(lambda: s.json("/api/imports")["problem"]))
        self.assertTrue(s.json("/api/state")["look"])
        status, _, data = s.ask("/healthz", cookie="x=y")
        self.assertEqual((status, "EmailArchive/exports" in json.loads(data)["problem"]), (503, True))
        os.rename(p.exports + " away", p.exports)
        until(lambda: not s.json("/api/state")["look"])
        self.assertEqual(s.ask("/healthz")[0], 200)


class Stopping(Served):
    def test_it_stops_quickly_and_goes_on_afterwards(self):
        p = self.place()
        p.put("ann/a.mbox", mbox(*(mail(f"Number {n}", "words " * 200) for n in range(9000))))
        s = self.serve(p).sign_in()
        until(lambda: s.json("/api/state")["doing"].get("read"))
        self.assertLess(s.stop(), 6)
        self.assertEqual(s.program.returncode, 0)
        self.assertEqual(p.files(".part"), {})
        self.assertIn("stopped", s.said())
        s = self.serve(p).sign_in()
        done = s.has_read(1)["done"][0]
        self.assertEqual((done["read"], done["new"], len(p.files())), (9000, 9000, 9000))
        self.assertLess(s.stop(), 6)


class Large(Served):
    def test_an_email_with_many_large_photos(self):
        """Opened by three devices at once, it is still held in memory once."""
        p, photo = self.place(), os.urandom(1_000_000) * 2
        body = b"--b\nContent-Type: text/html\n\n" + b"".join(b'<img src="cid:%d@x">' % n for n in range(1, 13)) + b"\n" + b"".join(
            b"--b\nContent-Type: image/jpeg\nContent-ID: <%d@x>\nContent-Transfer-Encoding: base64\n\n%s" % (n, message.binascii.b2a_base64(bytes([n]) + photo)) for n in range(1, 13)) + b"--b--"
        p.put("ann/a.mbox", mbox(mail("Photos", body, content_type="multipart/related; boundary=b")))
        p.take_in()
        s = self.serve(p).sign_in()
        id_ = s.mails()[0]["id"]
        before, wrong = memory(s.program.pid), []

        def look(n: int) -> None:
            if s.ask(f"/api/mail/{id_}/part/{n}/picture")[2] != bytes([n]) + photo:
                wrong.append(n)
        some = [threading.Thread(target=look, args=(n,)) for n in list(range(1, 13)) * 3]
        for t in some:
            t.start()
        for t in some:
            t.join()
        self.assertEqual(wrong, [])
        self.assertLess(memory(s.program.pid) - before, 200)

    def test_a_slow_reader_gets_all_of_it(self):
        """The time limit is for one piece, not for the whole."""
        a, b = socket.socketpair()
        page = object.__new__(server.Page)
        page.command, page.request_version, page._headers_buffer, page.requestline = "GET", "HTTP/1.1", [], "GET / HTTP/1.1"
        page.wfile = socketserver._SocketWriter(a)
        a.settimeout(0.6)
        data, got = os.urandom(1_000_000), bytearray()

        def read():
            while more := b.recv(60_000):
                got.extend(more)
                time.sleep(len(more) / 800_000)
        t = threading.Thread(target=read)
        t.start()
        began = time.monotonic()
        page._send(200, data, "application/octet-stream")
        took = time.monotonic() - began
        a.close()
        t.join()
        b.close()
        self.assertEqual(bytes(got).partition(b"\r\n\r\n")[2], data)
        self.assertGreater(took, 0.6)


def memory(pid: int) -> float:
    """The memory of a program, in MB."""
    if os.path.exists(f"/proc/{pid}/status"):
        with open(f"/proc/{pid}/status") as f:
            return int(re.search(r"VmRSS:\s+(\d+)", f.read())[1]) / 1000
    return int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, check=True).stdout) / 1000


if __name__ == "__main__":
    unittest.main()
