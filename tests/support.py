"""What the tests share: a place of its own for each, and ways to put mail in it. All the mail is made up."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, HERE]

from archive import exports, jobs, message, store, textof            # noqa: E402

BOX = "Takeout/Mail/All mail Including Spam and Trash.mbox"


def mail(subject: str = "Hello", text: str = "Just a line.\n", **more) -> bytes:
    """A small email. Names of header lines as arguments: message_id="<1@x>". None leaves one out."""
    head = {"message_id": f"<{(subject or 'x').replace(' ', '.')}@example.com>", "date": "Fri, 07 Mar 2014 14:32:00 +0000",
            "from": "Ann Example <ann@example.com>", "to": "Bob Example <bob@example.org>", "subject": subject} | more
    lines = "".join(f"{k.replace('_', '-').title()}: {v}\n" for k, v in head.items() if v is not None)
    return lines.encode() + b"\n" + (text if isinstance(text, bytes) else text.encode())


def with_file(subject: str, name: str, kind: str, data: bytes, text: str = "See the file.\n", **more) -> bytes:
    body = (f"--b1\nContent-Type: text/plain; charset=utf-8\n\n{text}\n--b1\nContent-Type: {kind}; name=\"{name}\"\n"
            f"Content-Disposition: attachment; filename=\"{name}\"\nContent-Transfer-Encoding: base64\n\n").encode()
    return mail(subject, body + base64.encodebytes(data) + b"\n--b1--\n", mime_version="1.0", content_type='multipart/mixed; boundary="b1"', **more)


def _got(raw: bytes, how: str) -> bytes:
    """When a mailbox file says that an email came: when it was sent. One without a date came on 7 March 2014."""
    return time.strftime(how, time.gmtime(message.when(message.head_of(message.as_kept(raw)).get("date")) or 1394202720)).encode()


def google(*mails) -> bytes:
    """A mailbox file as Google writes it, from emails or (labels, email)."""
    out = []
    for n, m in enumerate(mails):
        labels, raw = m if isinstance(m, tuple) else ("Inbox", m)
        id_ = 1_460_000_000_000_000_000 + n
        quoted = b"\n".join(b">" + x if x.lstrip(b">").startswith(b"From ") else x for x in raw.rstrip(b"\n").split(b"\n"))
        out.append(b"From %d@xxx %s\r\nX-GM-THRID: %d\r\nX-Gmail-Labels: %s\r\n" % (id_, _got(raw, "%a %b %d %H:%M:%S +0000 %Y"), id_, labels.encode())
                   + quoted.replace(b"\n", b"\r\n") + b"\r\n\r\n")
    return b"".join(out)


def mbox(*mails) -> bytes:
    """A plain mailbox file, as Mail on a Mac writes it."""
    return b"".join(b"From ann@example.com " + _got(m, "%a %b %e %H:%M:%S %Y") + b"\n" + b"\n".join(
        b">" + x if x.startswith(b"From ") else x for x in m.rstrip(b"\n").split(b"\n")) + b"\n\n" for m in mails)


def zipped(files: dict, how: int = zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", how) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def tgz(files: dict) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


class Place:
    """An exports, a mail and an index folder that belong to one test."""

    def __init__(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="email-archive-"))
        self.exports, self.mail, self.index = (os.path.join(self.root, x) for x in ("exports", "mail", "index"))
        for x in (self.exports, self.mail, self.index):
            os.mkdir(x)
        self.env = os.environ | {"ARCHIVE_EXPORTS": self.exports, "ARCHIVE_MAIL": self.mail, "ARCHIVE_INDEX": self.index, "PYTHONPATH": ROOT}
        self.said = ""

    def close(self) -> None:
        for folder, below, _ in os.walk(self.root):                  # some tests shut a folder
            for x in below:
                if not os.path.islink(os.path.join(folder, x)):
                    os.chmod(os.path.join(folder, x), 0o755)
        shutil.rmtree(self.root)

    def put(self, path: str, data: bytes) -> str:
        """Puts a file in the exports folder."""
        full = os.path.join(self.exports, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
        return full

    def job(self, *args: str, ok: bool = True) -> int:
        """Runs a job here, in this program."""
        out, err, before = io.StringIO(), io.StringIO(), signal.getsignal(signal.SIGTERM)
        nice, os.nice, sync, os.sync = os.nice, lambda n: 0, os.sync, lambda: None      # a test does not outlive the machine
        first, textof.goes_first = textof.goes_first, lambda n: None
        jobs.EXPORTS, jobs.MAIL, jobs.INDEX = self.exports, self.mail, self.index
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = jobs.main(list(args))
        except Exception:
            if ok:
                raise
            code = 1
        finally:
            os.nice, os.sync, textof.goes_first = nice, sync, first
            signal.signal(signal.SIGTERM, before)
            self.said = err.getvalue()
            self.told = [json.loads(line) for line in out.getvalue().splitlines()]
        assert not ok or code == 0, self.said
        return code

    def start(self, *args: str, first: str = "") -> subprocess.Popen:
        """Starts a job as a program of its own."""
        return subprocess.Popen([sys.executable, "-c", f"import sys\nfrom archive import jobs, store\n{first}\nsys.exit(jobs.main(sys.argv[1:]))", *args],
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def waiting(self) -> list[exports.Export]:
        with contextlib.closing(self.db()) as db:
            done = {m for m, s in db.execute("SELECT mark, summary FROM import") if "finished" in json.loads(s)}
        return [e for e in exports.find(self.exports)[0] if e.mark not in done]

    def take_in(self) -> list[dict]:
        """Imports every export that was not read yet. Returns their summaries."""
        if store.state(self.index) != "ready":
            self.job("rebuild")
        out = []
        for e in self.waiting():
            self.job("import", e.mark)
            out.append(self.last())
        return out

    def last(self) -> dict:
        with contextlib.closing(self.db()) as db:
            return json.loads(db.execute("SELECT summary FROM import ORDER BY id DESC LIMIT 1").fetchone()[0])

    def db(self) -> sqlite3.Connection:
        return store.reading(self.index)

    def ask(self, sql: str, *values) -> list:
        with contextlib.closing(self.db()) as db:
            return [tuple(r) if len(r) > 1 else r[0] for r in db.execute(sql, values)]

    def files(self, end: str = ".eml") -> dict[str, bytes]:
        """Every file in the mail folder with that end, hidden ones too."""
        out = {}
        for folder, _, names in os.walk(self.mail):
            for name in names:
                if name.endswith(end):
                    with open(os.path.join(folder, name), "rb") as f:
                        out[os.path.relpath(os.path.join(folder, name), self.mail)] = f.read()
        return out

    def everything(self) -> dict:
        """What the index says, in a form that does not depend on the order things came in."""
        mails = {p: [d, s, r, sub, sent, f] for p, d, s, r, sub, sent, f in self.ask("SELECT path, date, sender, receivers, subject, sent, files FROM mail")}
        for p, a, l in self.ask("SELECT m.path, a.name, l.name FROM labelled x JOIN mail m ON m.id=x.mail JOIN label l ON l.id=x.label JOIN account a ON a.id=l.account ORDER BY 1,2,3"):
            mails[p].append((a, l))
        return {"mails": mails, "labels": sorted(self.ask("SELECT a.name, l.name, l.mails FROM label l JOIN account a ON a.id=l.account WHERE l.mails")),
                "files": sorted(self.ask("SELECT hash, size, kind, mails FROM file")), "faults": self.ask("SELECT * FROM fault")}


def dies_after(batches: int, half: bool = False) -> str:
    """For start(): the program is killed after so many batches of 40 emails, or halfway through the next one's files."""
    return f"""
import os
jobs.BATCH_MAILS, count, settle, replace = 40, [0, 0], store.Archive.settle, os.replace
def settled(archive):
    if count[0] == {batches}:
        if {half}: os.replace = halfway
        else: os.kill(os.getpid(), 9)
    settle(archive); count[0] += 1
def halfway(a, b):
    count[1] += 1
    if count[1] == 20: os.kill(os.getpid(), 9)
    replace(a, b)
store.Archive.settle = settled
"""


class Test(unittest.TestCase):
    maxDiff = 3000

    def place(self) -> Place:
        p = Place()
        self.addCleanup(p.close)
        return p

    def adds_up(self, s: dict) -> None:
        self.assertEqual(s["read"], s["new"] + s["held"] + s["again"] + s["spam"] + s["unreadable"], s)


@contextlib.contextmanager
def within(seconds: float):
    """Fails when what is inside takes much longer than it should (ten times, for slow machines)."""
    began = time.monotonic()
    yield
    took = time.monotonic() - began
    assert took < seconds * 10, f"took {took:.1f} s, expected about {seconds} s"


def as_kept(raw: bytes) -> bytes:
    return message.as_kept(raw)
