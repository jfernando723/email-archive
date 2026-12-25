"""The web page. Run as: python3 -m archive.server"""

from __future__ import annotations

import contextlib
import hashlib
import json
import mimetypes
import os
import queue
import re
import signal
import socket
import sqlite3
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import VERSION, message, search, settings, show, store, watch
from .jobs import EXPORTS, INDEX, MAIL, log

PORT = int(os.environ.get("ARCHIVE_PORT", "6245"))
LONGEST_POST = 10_000
MOST_AT_ONCE = 40                                                    # connections; a browser uses six
STAYS_OPEN = 30_000_000, 60                                          # bytes and seconds: the emails kept at hand
PIECE = 100_000
PAGE_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-src 'self'; "
               "manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
OPENS_IN_BROWSER = message.SHOWN | {"application/pdf"}

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "page")


def _page_files() -> dict[str, tuple[bytes, str, str]]:
    out = {}
    for name in os.listdir(HERE):
        with open(os.path.join(HERE, name), "rb") as f:
            data = f.read()
        kind = {"js": "text/javascript", "webmanifest": "application/manifest+json"}.get(name.rpartition(".")[2]) or mimetypes.guess_type(name)[0]
        if kind.startswith("text/"):
            kind += "; charset=utf-8"
        out["/" if name == "index.html" else "/" + name] = (data, kind, '"' + hashlib.sha256(data).hexdigest()[:20] + '"')
    return out


class No(Exception):
    """An answer other than the one that was hoped for."""

    def __init__(self, status: int, text: str, **more):
        super().__init__(text)
        self.status, self.more = status, {"error": text, **more}


class Index:
    """A few connections that stay open, so that a quiet hour writes nothing to the disk."""

    def __init__(self, watching: watch.Watch):
        self._watch, self._idle = watching, queue.LifoQueue()

    @contextlib.contextmanager
    def __call__(self):
        made, db = self._one()
        try:
            yield db
        except sqlite3.Error as e:
            db.close()
            if store.is_broken(e):
                self._watch.index_is_broken()
            raise
        except BaseException:
            self._back(made, db)
            raise
        self._back(made, db)

    def _one(self) -> tuple[int, sqlite3.Connection]:
        while not self._idle.empty():
            try:
                made, db = self._idle.get_nowait()
            except queue.Empty:
                break
            if made == self._watch.made_anew:
                return made, db
            db.close()                                               # it belongs to an index that was thrown away
        if store.state(INDEX) == "none":
            raise No(503, "The search index is being made. Try again in a minute.", wait=True)
        return self._watch.made_anew, store.reading(INDEX)

    def _back(self, made: int, db: sqlite3.Connection) -> None:
        if made != self._watch.made_anew or self._idle.qsize() >= 3:
            db.close()
        else:
            self._idle.put((made, db))


class Opened:
    """The emails that were opened last. One with twenty photos is asked for twenty times, but read once and held once."""

    def __init__(self):
        self._lock, self._held = threading.Lock(), {}                # by path: when it was last asked for, and the email

    def __call__(self, path: str) -> message.Mail:
        with self._lock:                                             # one after the other: a large one needs room
            mail = self._held.pop(path, (0, None))[1]
            if not mail:
                with open(os.path.join(MAIL, path), "rb") as f:
                    mail = message.opened(f.read())
            self._held[path] = time.monotonic(), mail
            while len(self._held) > 1 and sum(len(m.top.data) for _, m in self._held.values()) > STAYS_OPEN[0]:
                del self._held[next(iter(self._held))]
            return mail

    def tidy(self) -> None:
        """Lets go of what nobody has asked for in the last minute."""
        if self._held:
            with self._lock:
                self._held = {p: x for p, x in self._held.items() if time.monotonic() - x[0] < STAYS_OPEN[1]}


class Page(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "EmailArchive", ""
    timeout = 60
    files: dict = {}
    settings: settings.Settings
    watch: watch.Watch
    index: Index
    opened = Opened()
    making = threading.Lock()                                        # one page at a time: that of a large email needs room

    def log_message(self, *_):                                       # addresses hold what was searched for: not for a log
        pass

    # ---- coming in

    def handle_one_request(self):
        self.server.waits[self.connection] = time.monotonic()        # until a whole request is here
        super().handle_one_request()

    def parse_request(self) -> bool:
        here = super().parse_request()
        self.server.waits.pop(self.connection, None)
        return here

    def do_GET(self):
        self._answer(None)

    do_HEAD = do_GET

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= LONGEST_POST or self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return self._json(413, {"error": "That is too much."})
        self.server.waits[self.connection] = time.monotonic()
        raw = self.rfile.read(length)
        self.server.waits.pop(self.connection, None)
        # A page of another site can make a browser send a form here, but not JSON.
        if self.headers.get_content_type() != "application/json":
            return self._json(415, {"error": "Not understood."})
        try:
            sent = json.loads(raw)
        except ValueError:
            sent = None
        if not isinstance(sent, dict):
            return self._json(400, {"error": "Not understood."})
        self._answer(sent)

    def _answer(self, sent: dict | None) -> None:
        try:
            address = urllib.parse.urlsplit(self.path)
            self.asked = {k: v[-1] for k, v in urllib.parse.parse_qs(address.query, max_num_fields=20).items()}
        except ValueError:
            return self._json(400, {"error": "Not understood."})
        try:
            self._route(address.path, sent)
        except No as e:
            self._json(e.status, e.more)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as e:
            log(f"a request failed: {type(e).__name__}: {e}")
            self.close_connection = True
            self._json(500, {"error": "Something went wrong here. The log of the container says what."})

    def _route(self, path: str, sent: dict | None) -> None:
        if sent is None and path in self.files:
            return self._file(*self.files[path])
        if path == "/healthz":
            return self._health()
        for what, pattern, do in ROUTES:
            m = pattern.fullmatch(path)
            if m and what == ("GET" if sent is None else "POST"):
                if do not in OPEN and not self._signed_in():
                    raise No(401, "Please sign in.")
                return do(self, *(m.groups() if sent is None else (sent, *m.groups())))
        raise No(404, "There is nothing here.")

    def _signed_in(self) -> int:
        for piece in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = piece.strip().partition("=")
            if name == settings.COOKIE and (left := self.settings.signed_in(value)):
                return left
        return 0

    def _number(self, name: str) -> int | None:
        value = self.asked.get(name, "")
        return int(value) if re.fullmatch(r"-?\d{1,15}", value) else None

    # ---- going out

    def _send(self, status: int, data: bytes, kind: str, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in ({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                             "X-DNS-Prefetch-Control": "off", "Cross-Origin-Resource-Policy": "same-origin"}
                            | {k.replace("_", "-"): v for k, v in headers.items()}).items():
            if value:
                self.send_header(name, value)
        self.end_headers()
        rest = memoryview(data if self.command != "HEAD" else b"")
        while rest:                                                  # in pieces, because the time limit is for each of them
            self.wfile.write(rest[:PIECE])
            rest = rest[PIECE:]

    def _json(self, status: int, what: dict, **headers: str) -> None:
        self._send(status, json.dumps(what, ensure_ascii=False).encode("utf-8", "replace"), "application/json", **headers)

    def _file(self, data: bytes, kind: str, tag: str) -> None:
        headers = {"Cache_Control": "no-cache", "ETag": tag}
        if self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            for name, value in headers.items():
                self.send_header(name.replace("_", "-"), value)
            self.end_headers()
            return
        self._send(200, data, kind, **headers, Content_Security_Policy=PAGE_POLICY if kind.startswith("text/html") else "")

    def _health(self) -> None:
        wrong = watch.trouble()
        if not wrong and not self.watch.is_alive():
            wrong = "The part that looks for exports has stopped."
        self._json(503 if wrong else 200, {"ok": not wrong, "version": VERSION} | ({"problem": wrong} if wrong else {}))

    # ---- signing in

    def state(self) -> None:
        first = not self.settings.is_set                             # looks for RESET PASSWORD too, which signs everybody out
        left = self._signed_in()
        if not left:
            return self._json(200, {"signed_in": False, "first": first, "version": VERSION})
        fresh = self._cookie() if left < (settings.DAYS - 1) * 86400 else ""
        w = self.watch
        out: dict = {"signed_in": True, "version": VERSION, "doing": w.now, "accounts": [], "mails": 0, "files": 0,
                     "look": bool(w.problem or w.outside or w.unsettled or any(x["why"] == "failed" for x in w.waiting))}      # something on the imports page needs a person
        try:
            with self.index() as db:
                out["mails"] = db.execute("SELECT count(*) FROM mail").fetchone()[0]
                out["files"] = db.execute("SELECT count(*) FROM file").fetchone()[0]
                out["look"] = out["look"] or store.anything_wrong(db)
                for a in db.execute("SELECT id, name FROM account ORDER BY name COLLATE NOCASE").fetchall():
                    labels = db.execute("SELECT id, name, mails FROM label WHERE account = ? ORDER BY name COLLATE NOCASE", (a["id"],)).fetchall()
                    out["accounts"].append({"name": a["name"], "labels": [dict(x) for x in labels]})
        except No:
            out["doing"] = out["doing"] or {"doing": "indexing", "done": 0, "total": 0}
        self._json(200, out, Set_Cookie=fresh)

    def _cookie(self) -> str:
        return f"{settings.COOKIE}={self.settings.cookie()}; Path=/; HttpOnly; SameSite=Strict; Max-Age={settings.DAYS * 86400}"

    def sign_in(self, sent: dict) -> None:
        if not self.settings.is_set:
            raise No(409, "No password has been chosen yet.", first=True)
        wait = self.settings.seconds_to_wait()
        if wait:
            raise No(429, f"Too many wrong passwords. Wait {wait} second{'s' if wait > 1 else ''}.", wait=wait)
        if not self.settings.is_right(sent.get("password")):
            raise No(403, "That is not the password.")
        self._json(200, {"ok": True}, Set_Cookie=self._cookie())

    def choose(self, sent: dict) -> None:
        """The first password, or a new one in place of the old."""
        new, wrong = sent.get("new"), settings.wrong_with(sent.get("new"))
        if not self.settings.is_set:
            if wrong:
                raise No(400, wrong)
            if not self.settings.choose_first(new):
                raise No(409, "Somebody else has just chosen a password.")
        else:
            if not self._signed_in():
                raise No(401, "Please sign in.")
            if not self.settings.is_right(sent.get("old")):
                wait = self.settings.seconds_to_wait()
                raise No(403, f"The old password is not right. Wait {wait} s." if wait else "The old password is not right.")
            if wrong:
                raise No(400, wrong)
            self.settings.choose(new)
        self._json(200, {"ok": True}, Set_Cookie=self._cookie())

    def sign_out(self, _: dict) -> None:
        self._json(200, {"ok": True}, Set_Cookie=f"{settings.COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")

    # ---- the emails

    def _after(self) -> tuple[int, int] | None:
        d, i = self._number("date"), self._number("id")
        return (d, i) if d is not None and i is not None else None

    def _minutes(self) -> int:
        return max(-900, min(900, self._number("minutes") or 0))

    def list(self) -> None:
        after = self._after()
        with self.index() as db:
            rows, total = search.mails(db, search.Asked(self.asked.get("q", ""), self._minutes()), self._number("label"), self.asked.get("year"),
                                       self._minutes(), after, count=after is None)
        self._json(200, {"mails": rows, "more": len(rows) == search.PAGE, "total": total})

    def years(self) -> None:
        with self.index() as db:
            found = search.years(db, search.Asked(self.asked.get("q", ""), self._minutes()), self._number("label"), self._minutes())
        self._json(200, {"years": found})

    def file_list(self) -> None:
        after = self._after()
        with self.index() as db:
            rows, total = search.files(db, self.asked.get("q", ""), self.asked.get("kind", ""), after, count=after is None)
            kinds = [r[0] for r in db.execute("SELECT DISTINCT kind FROM file")] if after is None else None
        self._json(200, {"files": rows, "more": len(rows) == search.PAGE, "total": total, "kinds": kinds})

    def file_mails(self, id_: str) -> None:
        with self.index() as db:
            rows = db.execute(f"SELECT {search.COLUMNS} FROM attached a JOIN mail m ON m.id = a.mail WHERE a.file = ? "
                              "GROUP BY m.id ORDER BY m.date DESC, m.id DESC LIMIT 200", (int(id_),)).fetchall()
        self._json(200, {"mails": [dict(r) for r in rows]})

    def _open(self, id_: str) -> tuple[sqlite3.Row, message.Mail]:
        with self.index() as db:
            row = db.execute("SELECT * FROM mail WHERE id = ?", (int(id_),)).fetchone()
        if not row:
            raise No(404, "That email is not in the archive.")
        try:
            return row, self.opened(row["path"])
        except OSError as e:
            raise No(410, f"The file of this email cannot be read: EmailArchive/mail/{row['path']}") from e

    def mail(self, id_: str) -> None:
        row, mail = self._open(id_)
        with self.index() as db:
            labels = db.execute("SELECT a.name AS account, n.name FROM labelled l JOIN label n ON n.id = l.label JOIN account a ON a.id = n.account "
                                "WHERE l.mail = ? ORDER BY a.name, n.name", (row["id"],)).fetchall()
            others = db.execute("SELECT id, date, sender, subject FROM mail WHERE thread = ? AND id <> ? ORDER BY date LIMIT 200",
                                (row["thread"], row["id"])).fetchall() if row["thread"] is not None else []
        shown = mail.pictures_shown()
        self._json(200, {
            "id": row["id"], "subject": mail.subject, "date": row["date"], "size": row["size"], "path": row["path"],
            "from": mail.people("from") or mail.people("sender"), "to": mail.people("to"), "cc": mail.people("cc"), "bcc": mail.people("bcc"),
            "reply_to": mail.people("reply-to"), "labels": [dict(x) for x in labels], "thread": [dict(x) for x in others],
            "files": [{"n": f.n, "name": f.name, "size": f.part.size, "kind": store.kind_of(f.name, f.type),
                       "opens": f.type in OPENS_IN_BROWSER or f.type == "text/plain", "shown": f.n in shown} for f in mail.files()]})

    def mail_page(self, id_: str) -> None:
        _, mail = self._open(id_)
        pictures = self.asked.get("pictures") == "1"
        how = f"/api/mail/{int(id_)}", pictures, self.asked.get("head") == "1", self._minutes()
        with self.making:
            try:
                made = show.page(mail, *how)
            except Exception as e:                                   # better the plain text of it than nothing
                log(f"the page of an email could not be made: {type(e).__name__}: {e}")
                made = show.page(message.Raw(mail.top.data), *how)
        self._send(200, made, "text/html; charset=utf-8",
                   Content_Security_Policy=show.POLICY_WITH_PICTURES if pictures else show.POLICY)

    def part(self, id_: str, n: str, name: str) -> None:
        _, mail = self._open(id_)
        if int(n) >= len(mail.leaves):
            raise No(404, "That email has no such attachment.")
        part = mail.leaves[int(n)]
        kind = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}.get(part.type, part.type)
        name = next((f.name for f in mail.files() if f.n == int(n)), urllib.parse.unquote(name))
        data, save = part.content(), self.asked.get("save") == "1"
        if save or part.type not in OPENS_IN_BROWSER and part.type != "text/plain":
            return self._send(200, data, "application/octet-stream", Content_Disposition=_as_file(name), Content_Security_Policy="sandbox; default-src 'none'")
        if part.type == "text/plain":
            data, kind = message.as_text(data, part.head.get_content_charset()).encode("utf-8", "replace"), "text/plain; charset=utf-8"
        # A PDF opens in the browser's own reader, which such a policy would keep from starting.
        self._send(200, data, kind, Content_Disposition=_as_file(name, "inline"),
                   Content_Security_Policy="frame-ancestors 'self'" if part.type == "application/pdf" else "sandbox; default-src 'none'; img-src 'self'")

    def original(self, id_: str) -> None:
        row, mail = self._open(id_)
        data = mail.top.data
        if isinstance(mail, message.Raw):                            # what is held is not the file
            with open(os.path.join(MAIL, row["path"]), "rb") as f:
                data = f.read()
        self._send(200, data, "application/octet-stream", Content_Disposition=_as_file(os.path.basename(row["path"])))

    # ---- the exports

    def imports(self) -> None:
        w = self.watch
        out = {"doing": w.now, "waiting": w.waiting, "outside": w.outside, "problem": w.problem, "done": [], "gone": [], "lost": [], "damaged": []}
        with self.index() as db:
            for r in db.execute("SELECT id, list, summary FROM import ORDER BY id DESC LIMIT 200"):
                s = json.loads(r["summary"])
                if "finished" in s:
                    out["done"].append({"id": r["id"], "list": r["list"], **s, "files": s["file_count"],
                                        "there": any(os.path.exists(os.path.join(EXPORTS, f[0])) for f in s["files"][:1])})
            out["gone"] = [dict(r) for r in db.execute("SELECT m.id, m.subject, m.date, m.path, f.what FROM fault f JOIN mail m ON m.id = f.mail LIMIT 200")]
            out["lost"] = [r["path"] for r in db.execute("SELECT path FROM lost ORDER BY path LIMIT 200")]
            out["damaged"] = json.loads(store.get(db, "damaged", "[]"))
            out["checked"], out["checked_mails"] = store.get(db, "checked"), store.get(db, "checked_mails")
        self._json(200, out)

    def import_list(self, id_: str) -> None:
        with self.index() as db:
            row = db.execute("SELECT list FROM import WHERE id = ?", (int(id_),)).fetchone()
        try:
            with open(os.path.join(MAIL, row["list"] + ".csv"), "rb") as f:
                self._send(200, f.read(), "application/octet-stream", Content_Disposition=_as_file(os.path.basename(row["list"]) + ".csv"))
        except (OSError, TypeError) as e:
            raise No(404, "There is no list of that import.") from e

    def read_again(self, sent: dict) -> None:
        if not re.fullmatch(r"[0-9a-f]{64}", str(sent.get("mark"))):
            raise No(400, "Not understood.")
        self.watch.read_again(sent["mark"])
        self._json(200, {"ok": True})


def _as_file(name: str, how: str = "attachment") -> str:
    plain = re.sub(r"[^A-Za-z0-9 ._()-]", "_", name) or "file"
    return f"{how}; filename=\"{plain}\"; filename*=UTF-8''{urllib.parse.quote(name, safe='')}"


ROUTES = [(what, re.compile(pattern), do) for what, pattern, do in (
    ("GET", r"/api/state", Page.state),
    ("POST", r"/api/sign-in", Page.sign_in),
    ("POST", r"/api/password", Page.choose),
    ("POST", r"/api/sign-out", Page.sign_out),
    ("GET", r"/api/list", Page.list),
    ("GET", r"/api/years", Page.years),
    ("GET", r"/api/files", Page.file_list),
    ("GET", r"/api/files/(\d{1,12})/mails", Page.file_mails),
    ("GET", r"/api/mail/(\d{1,12})", Page.mail),
    ("GET", r"/api/mail/(\d{1,12})/page", Page.mail_page),
    ("GET", r"/api/mail/(\d{1,12})/part/(\d{1,4})/([^/]{1,1000})", Page.part),
    ("GET", r"/api/mail/(\d{1,12})/original", Page.original),
    ("GET", r"/api/imports", Page.imports),
    ("GET", r"/api/imports/(\d{1,9})/list", Page.import_list),
    ("POST", r"/api/read-again", Page.read_again),
)]
OPEN = {Page.state, Page.sign_in, Page.choose, Page.sign_out}        # these look after themselves; all others need a sign-in


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, *args):
        super().__init__(*args)
        self._room = threading.BoundedSemaphore(MOST_AT_ONCE)
        self.waits: dict[socket.socket, float] = {}                  # connections on which nothing is asked at the moment, and since when

    def service_actions(self):                                       # twice a second
        Page.opened.tidy()

    def process_request(self, request, client_address):
        for seconds in (0, *[0.5] * 10):
            if self._room.acquire(timeout=seconds):
                return super().process_request(request, client_address)
            self._let_go()
        self.shutdown_request(request)

    def _let_go(self) -> None:
        """Ends the connection that has been open the longest without asking anything. A browser opens another when it needs one."""
        waiting = sorted(self.waits.copy().items(), key=lambda x: x[1])
        for connection, _ in waiting[:1]:
            self.waits.pop(connection, None)
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.waits.pop(request, None)
            self._room.release()

    def handle_error(self, request, client_address):
        kind, e = sys.exc_info()[:2]
        if not issubclass(kind, (ConnectionError, TimeoutError)):
            log(f"a connection failed: {kind.__name__}: {e}")


def main() -> None:
    log(f"Email Archive {VERSION} starts on port {PORT}, as user {os.getuid()}:{os.getgid()}")
    os.umask(0o022)
    Page.files = _page_files()
    Page.settings = settings.Settings(INDEX, MAIL)
    Page.watch = watch.Watch(float(os.environ.get("ARCHIVE_EVERY", watch.EVERY)))
    Page.index = Index(Page.watch)
    if wrong := watch.trouble():
        log(f"ERROR {wrong}")
    server = Server(("0.0.0.0", PORT), Page)

    def stop(*_):
        Page.watch.stop()
        threading.Thread(target=server.shutdown).start()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    Page.watch.start()
    server.serve_forever()
    Page.watch.join(timeout=5)
    log("stopped")


if __name__ == "__main__":
    main()
