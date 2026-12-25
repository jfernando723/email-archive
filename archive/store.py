"""The email files, the plain lists beside them, and the search index.

    mail/READ ME FIRST.txt
    mail/<account>/2014/03/2014-03-07_1432_dinner-on-friday_a1b2c3d4e5f6.eml
    mail/<account>/import-lists/2026-12-24_1032_takeout-20261224T101500Z.csv and .json

The folder above is the archive. The index only makes it quick to search, and is made again from
the folder when it is lost. So everything worth keeping has to be in the folder: the emails, and,
in the lists, which account and labels each one was found under.

Files are written once and never changed. The end of a file's name is the beginning of
message.identity(), so a file can be checked against its own name with nothing else at hand.
"""

from __future__ import annotations

import collections
import contextlib
import csv
import hashlib
import json
import os
import re
import signal
import sqlite3
import time
import unicodedata
import urllib.parse

from . import VERSION, exports, message, search, textof

INDEX_VERSION = 1
LISTS = "import-lists"
NO_DATE = "no date"
MOST_TEXT = 5_000_000                                                # letters of one email that can be searched
MOST_INSIDE = 3_000_000                                              # and of everything attached to it
MOST_SECONDS = 180                                                   # of a processor, for taking one email apart. An ordinary one needs a hundredth

SCHEMA = """
CREATE TABLE meta(name TEXT PRIMARY KEY, value) WITHOUT ROWID;
CREATE TABLE account(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE label(id INTEGER PRIMARY KEY, account INTEGER NOT NULL, name TEXT NOT NULL,   -- '' stands for all of an account
                   mails INTEGER NOT NULL DEFAULT 0, UNIQUE(account, name));
CREATE TABLE mail(id INTEGER PRIMARY KEY,
                  key BLOB NOT NULL UNIQUE,       -- message.identity
                  path TEXT NOT NULL UNIQUE,      -- below the mail folder
                  hash BLOB NOT NULL,             -- SHA-256 of the file, for the check
                  size INTEGER NOT NULL,
                  date INTEGER NOT NULL,          -- seconds since 1970, 0 if unknown
                  sender TEXT NOT NULL, receivers TEXT NOT NULL, subject TEXT NOT NULL, preview TEXT NOT NULL,
                  sent INTEGER NOT NULL DEFAULT 0, files INTEGER NOT NULL, thread INTEGER,
                  added_by INTEGER);              -- the import that brought it
CREATE INDEX mail_by_date ON mail(date, id);
CREATE INDEX mail_dates ON mail(id, date);        -- small enough to go through for a word that is in most emails
CREATE INDEX mail_by_thread ON mail(thread, date) WHERE thread IS NOT NULL;
CREATE TABLE labelled(label INTEGER, date INTEGER, mail INTEGER, PRIMARY KEY(label, date, mail)) WITHOUT ROWID;
CREATE INDEX labelled_by_mail ON labelled(mail);
CREATE TABLE file(id INTEGER PRIMARY KEY, hash BLOB NOT NULL UNIQUE, size INTEGER NOT NULL, kind TEXT NOT NULL,
                  name TEXT NOT NULL, date INTEGER NOT NULL, mails INTEGER NOT NULL);
CREATE INDEX file_by_date ON file(date, id);
CREATE TABLE attached(mail INTEGER, n INTEGER, file INTEGER NOT NULL, name TEXT NOT NULL, PRIMARY KEY(mail, n)) WITHOUT ROWID;
CREATE INDEX attached_by_file ON attached(file, mail);
CREATE TABLE import(id INTEGER PRIMARY KEY, list TEXT NOT NULL UNIQUE, mark TEXT NOT NULL, summary TEXT NOT NULL);
CREATE TABLE fault(mail INTEGER PRIMARY KEY, what TEXT NOT NULL);
CREATE TABLE lost(key BLOB PRIMARY KEY, path TEXT NOT NULL) WITHOUT ROWID;     -- named in a list, but not in the folder when the index was made
CREATE VIRTUAL TABLE words USING fts5(subject, sender, receivers, files, body, inside,
                                      content='', columnsize=0, tokenize='unicode61 remove_diacritics 2');
"""

READ_ME = """These are emails, kept by a program called Email Archive.

Every file that ends in .eml is one complete email with everything that was attached to it.
Any mail program opens it: double-click it. Nothing else is needed to read it, not even
Email Archive.

  <account> / <year> / <month> / <date>_<time>_<subject>_<fingerprint>.eml

  The time is UTC. The fingerprint is worked out from the email itself, so that a damaged
  file can be told.

  <account> / import-lists   holds one list for each export that was read (.csv, opens in
  Excel or Numbers): every email in it, its labels, and whether it was new. The .json beside
  it is the summary.

Please do not rename, change or delete anything in here.

To move the archive to another machine, copy this whole folder. Email Archive makes its
search index again from it.
"""


class NotWhole(Exception):
    """The disk gave back something other than what was written. The text is for the Imports page."""


# ------------------------------------------------------------------------- names ---

def slug(text: str, most: int = 50) -> str:
    """A piece of text as it may stand in a file name on any system."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
    return words[:most].rpartition("-")[0] or words[:most] if len(words) > most else words


def folder_name(account: str) -> str:
    """An account's name as a folder on any system. It is what the folder in exports is called."""
    name = re.sub(r"[\x00-\x1f\x7f/\\:*?\"<>|]", "_", unicodedata.normalize("NFC", account)).strip(" .")
    return name.encode("utf-8", "replace")[:100].decode("utf-8", "ignore").strip(" .") or "account"       # a disk counts bytes, not letters


def path_for(account: str, date: int, subject: str, key: bytes) -> str:
    what = slug(subject) or "email"
    if not date:
        return f"{folder_name(account)}/{NO_DATE}/no-date_{what}_{key.hex()[:12]}.eml"
    t = time.gmtime(date)
    return f"{folder_name(account)}/{t.tm_year}/{t.tm_mon:02}/{time.strftime('%Y-%m-%d_%H%M', t)}_{what}_{key.hex()[:12]}.eml"


_NAMED = re.compile(r"(?:(\d{4}-\d\d-\d\d_\d{4})|no-date)_.*_([0-9a-f]{12})\.eml$")


def from_name(path: str) -> tuple[int | None, str]:
    """The date and the fingerprint in a file's name, as far as they are there."""
    m = _NAMED.search(os.path.basename(path))
    if not m:
        return None, ""
    try:
        return (message.when(time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.strptime(m[1], "%Y-%m-%d_%H%M"))) if m[1] else None), m[2]
    except ValueError:
        return None, m[2]


# ------------------------------------------------------------------------ labels ---

_SAME = {"inbox": "Inbox", "sent": "Sent", "sent messages": "Sent", "sent items": "Sent", "sent mail": "Sent",
         "drafts": "Drafts", "draft": "Drafts", "starred": "Starred", "flagged": "Starred", "chat": "Chats", "chats": "Chats",
         "trash": "Trash", "bin": "Trash", "deleted messages": "Trash", "deleted items": "Trash", "archive": "Archive"}
_NOT_SHOWN = {"opened", "unread", "archived", "important", "all mail", "all mail including spam and trash"}


def shown_labels(labels) -> list[str]:
    """The labels that become folders on the page. The lists keep all of them."""
    out = []
    for x in labels:
        x = re.sub(r"^\[(gmail|google mail|imap)\]/", "", x, flags=re.I)
        if x.lower() not in _NOT_SHOWN and not x.lower().startswith("category "):
            out.append(_SAME.get(x.lower(), x))
    return list(dict.fromkeys(out))


# ----------------------------------------------------------------- opening the index ---

def index_file(index_dir: str) -> str:
    return os.path.join(index_dir, "index.db")


def reading(index_dir: str) -> sqlite3.Connection:
    """A connection that can only read."""
    db = sqlite3.connect(f"file:{urllib.parse.quote(index_file(index_dir))}?mode=ro", uri=True, timeout=30, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA cache_size=-8000")
    return db


def state(index_dir: str) -> str:
    """"ready", "unfinished" (it was being made when the program stopped), or "none"."""
    if not os.path.exists(index_file(index_dir)):
        return "none"
    try:
        db = reading(index_dir)
        try:
            if db.execute("PRAGMA user_version").fetchone()[0] != INDEX_VERSION:
                return "none"
            return "ready" if get(db, "ready") else "unfinished"
        finally:
            db.close()
    except sqlite3.Error:
        return "none"


def is_broken(e: Exception) -> bool:
    """Whether a fault means that the index itself is damaged, and has to be made again."""
    return isinstance(e, sqlite3.DatabaseError) and any(x in str(e) for x in ("malformed", "not a database", "corrupt"))


def anything_wrong(db: sqlite3.Connection) -> bool:
    """Whether files of the archive are missing or damaged, as far as is known."""
    return bool(db.execute("SELECT 1 FROM fault UNION ALL SELECT 1 FROM lost LIMIT 1").fetchone()) or get(db, "damaged", "[]") != "[]"


def get(db: sqlite3.Connection, name: str, otherwise=None):
    row = db.execute("SELECT value FROM meta WHERE name=?", (name,)).fetchone()
    return row[0] if row else otherwise


def forget_index(index_dir: str) -> None:
    for end in ("", "-wal", "-shm"):
        try:
            os.unlink(index_file(index_dir) + end)
        except FileNotFoundError:
            pass


# --------------------------------------------------------------------------- adding ---

_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb\x00-\x08\x0b-\x1f\x7f]+")


def one_line(text: str, most: int) -> str:
    return " ".join(_INVISIBLE.sub("", text[:most * 12]).split())[:most]


_KINDS = {"picture": "jpg jpeg png gif webp bmp tif tiff heic heif svg psd raw", "pdf": "pdf",
          "document": "doc docx docm dot dotx odt ott rtf txt md pages wpd wps tex html htm mht epub",
          "sheet": "xls xlsx xlsm xlsb ods csv tsv numbers", "slides": "ppt pptx pptm pps ppsx odp key",
          "sound or video": "mp3 m4a wav aac ogg flac amr wma mp4 mov m4v avi mkv wmv mpg mpeg 3gp webm",
          "archive": "zip rar 7z gz tgz tar bz2 xz dmg iso", "calendar or contact": "ics vcs vcf", "email": "eml msg"}
_KIND = {end: kind for kind, ends in _KINDS.items() for end in ends.split()}


def kind_of(name: str, mime: str) -> str:
    kind = _KIND.get(name.rpartition(".")[2].lower())
    if kind:
        return kind
    if mime.startswith("image/"):
        return "picture"
    if mime.startswith(("audio/", "video/")):
        return "sound or video"
    return {"application/pdf": "pdf", "text/plain": "document", "message/rfc822": "email", "text/calendar": "calendar or contact"}.get(mime, "other")


def names(pairs, most: int = 6) -> str:
    return ", ".join(n or a for n, a in pairs[:most]) + (" and others" if len(pairs) > most else "")


def in_full(pairs, most: int = 50) -> str:
    return ", ".join(f"{n} <{a}>" if n and a else n or a for n, a in pairs[:most]) + (f" and {len(pairs) - most} more" if len(pairs) > most else "")


class TooSlow(Exception):
    """An email takes so long that something about it must be odd."""


@contextlib.contextmanager
def _in_time(seconds: float):
    """Raises TooSlow when what is inside keeps the processor busy for longer. Only for a program's main thread."""
    def stop(*_):
        raise TooSlow
    before = signal.signal(signal.SIGVTALRM, stop)
    signal.setitimer(signal.ITIMER_VIRTUAL, seconds, seconds)        # and again, should somebody on the way have caught it
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_VIRTUAL, 0)
        signal.signal(signal.SIGVTALRM, before)


class Archive:
    """The one that writes. There is never more than one at a time (jobs.py sees to it)."""

    def __init__(self, mail: str, index_dir: str):
        self.mail, self.index_dir = mail, index_dir
        self.db = sqlite3.connect(index_file(index_dir), timeout=60)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA cache_size=-32000; PRAGMA temp_store=MEMORY;")
        if self.db.execute("PRAGMA user_version").fetchone()[0] != INDEX_VERSION:
            self.db.executescript(f"BEGIN; {SCHEMA} PRAGMA user_version={INDEX_VERSION}; COMMIT;")
        self._waiting: dict[str, tuple[str, bytes]] = {}             # files written, but not yet known to be on the disk: (now called, hash)
        self._made: set[str] = set()                                 # folders known to exist
        self._ids: dict = {}                                         # accounts and labels
        self._seen_texts: collections.OrderedDict = collections.OrderedDict()   # attachments come in twos and threes

    def close(self) -> None:
        self.db.close()

    def set(self, name: str, value) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (name, value))

    def forget_what_was_found(self) -> None:
        """An email that was missing when the index was made, and has come back since, is not missing any more."""
        self.db.execute("DELETE FROM lost WHERE key IN (SELECT key FROM mail)")

    # ---- an email

    def held(self, key: bytes) -> sqlite3.Row | None:
        return self.db.execute("SELECT id, path, date, sender, receivers, subject, added_by FROM mail WHERE key=?", (key,)).fetchone()

    def keep(self, kept: bytes, key: bytes, account: str, otherwise: int | None, added_by: int | None) -> bool:
        """Writes a new email to its file, and puts it in the index. It is safe once settle() has returned.

        Says whether it could be taken apart. If not, it is kept all the same, and its plain text can be searched.
        """
        path, whole = self._enter(kept, key, otherwise, added_by, account)
        self._write(path, kept, key)
        return whole

    def _enter(self, kept: bytes, key: bytes, otherwise: int | None, added_by: int | None, account: str, path: str = "") -> tuple[str, bool]:
        """Puts an email in the index, whatever is wrong with it: one odd email must not keep all others out."""
        if not self.db.in_transaction:
            self.db.execute("BEGIN")
        for opened in (message.opened, message.Raw):
            self.db.execute("SAVEPOINT one_email")
            try:
                with _in_time(MOST_SECONDS):
                    mail = opened(kept)
                    date = mail.date(otherwise) or 0
                    there = path or path_for(account, date, mail.subject, key)
                    self._index(mail, kept, key, there, date, added_by)
                break
            except (OSError, MemoryError, sqlite3.Error):            # not the email's fault
                raise
            except Exception:
                if opened is message.Raw:
                    raise
                self.db.execute("ROLLBACK TO one_email")
        self.db.execute("RELEASE one_email")
        return there, type(mail) is message.Mail

    def mend(self, row: sqlite3.Row, kept: bytes, key: bytes) -> bool:
        """Puts back the file of an email that is held, if it is gone or was found damaged."""
        full = os.path.join(self.mail, row["path"])
        if full in self._waiting:                                    # it came a moment ago
            return False
        if os.path.exists(full):
            if not self.db.execute("SELECT 1 FROM fault WHERE mail=?", (row["id"],)).fetchone():
                return False
        self._write(row["path"], kept, key)
        self.db.execute("UPDATE mail SET hash=?, size=? WHERE id=?", (hashlib.sha256(kept).digest(), len(kept), row["id"]))
        self.db.execute("DELETE FROM fault WHERE mail=?", (row["id"],))
        return True

    def take_in(self, path: str) -> bool:
        """Puts a file that is already in the mail folder in the index. Says whether the file is whole."""
        with open(os.path.join(self.mail, path), "rb") as f:
            kept = f.read()
        key = message.identity(kept)
        date, print_ = from_name(path)
        if print_ and not key.hex().startswith(print_):
            return False
        row = self.held(key)
        if row and row["path"] != path and not os.path.exists(os.path.join(self.mail, row["path"])):
            self.db.execute("UPDATE mail SET path=?, hash=?, size=? WHERE id=?", (path, hashlib.sha256(kept).digest(), len(kept), row["id"]))
            self.db.execute("DELETE FROM fault WHERE mail=?", (row["id"],))      # somebody moved it: it is not gone
        if not row:
            self._enter(kept, key, date, None, "", path)
        return True

    def _write(self, path: str, kept: bytes, key: bytes) -> None:
        full = os.path.join(self.mail, path)
        folder, name = os.path.split(full)
        if folder not in self._made:
            os.makedirs(folder, exist_ok=True)
            self._made.add(folder)
        if os.path.exists(full):                                     # left by an import that was stopped before it was settled
            with open(full, "rb") as f:
                if f.read() == kept:
                    self._waiting[full] = "", hashlib.sha256(kept).digest()
                    return
        part = os.path.join(folder, f".{name}.part")
        self._waiting[full] = part, hashlib.sha256(kept).digest()
        with open(part, "wb") as f:
            f.write(kept)

    def settle(self) -> None:
        """Returns once everything added so far is on the disk, has been read back and is the same."""
        if self._waiting:
            os.sync()
            for full, (part, _) in self._waiting.items():
                if part:
                    os.replace(part, full)
            os.sync()
            for full, (_, digest) in self._waiting.items():
                if hash_on_disk(full) != digest:
                    raise NotWhole(f"{os.path.relpath(full, self.mail)} was written, but the disk gave back something else")
            self._waiting.clear()
        self.db.commit()

    def give_up(self) -> None:
        """After a fault: takes back what was not settled."""
        self.db.rollback()
        for part, _ in self._waiting.values():
            if part and os.path.exists(part):
                os.unlink(part)
        self._waiting.clear()

    # ---- its place in the index

    def _index(self, mail: message.Mail, kept: bytes, key: bytes, path: str, date: int, added_by: int | None) -> int:
        sender = mail.people("from") or mail.people("sender") or mail.people("return-path")
        to = mail.people("to") + mail.people("cc") + mail.people("bcc")
        text = mail.text(MOST_TEXT)
        files = mail.files()
        called, inside, left = [], [], MOST_INSIDE
        id_ = self.db.execute(
            "INSERT INTO mail(key,path,hash,size,date,sender,receivers,subject,preview,files,thread,added_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (key, path, hashlib.sha256(kept).digest(), len(kept), date, one_line(names(sender, 2), 200), one_line(names(to), 300),
             one_line(mail.subject, 500), one_line(text, 200), len(files), mail.thread(), added_by)).lastrowid
        for f in files:
            data = f.part.content()
            digest = hashlib.sha256(data).digest()
            row = self.db.execute("SELECT id FROM file WHERE hash=?", (digest,)).fetchone()
            if row:
                self.db.execute("UPDATE file SET mails=mails+1, date=max(date,?) WHERE id=?", (date, row[0]))
            else:
                row = [self.db.execute("INSERT INTO file(hash,size,kind,name,date,mails) VALUES(?,?,?,?,?,1)",
                                       (digest, len(data), kind_of(f.name, f.type), f.name, date)).lastrowid]
            self.db.execute("INSERT INTO attached VALUES(?,?,?,?)", (id_, f.n, row[0], f.name))
            called.append(f.name)
            if left > 0:
                if digest not in self._seen_texts:
                    self._seen_texts[digest] = textof.words(f.name, f.type, data)
                    if len(self._seen_texts) > 8:
                        self._seen_texts.popitem(last=False)
                inside.append(self._seen_texts[digest][:left])
                left -= len(inside[-1])
            data = b""                                               # before the next one is unpacked
        flat = [" ".join(f"{n} {a}" for n, a in who) for who in (sender + mail.people("reply-to"), to)]
        self.db.execute("INSERT INTO words(rowid,subject,sender,receivers,files,body,inside) VALUES(?,?,?,?,?,?,?)",
                        (id_, *map(search.findable, (mail.subject, *flat, "\n".join(called), text[:MOST_TEXT], "\n".join(inside)))))
        return id_

    def _id(self, table: str, **of) -> int:
        at = (table, *of.values())
        if at not in self._ids:
            where = " AND ".join(f"{c}=?" for c in of)
            row = self.db.execute(f"SELECT id FROM {table} WHERE {where}", tuple(of.values())).fetchone()
            self._ids[at] = row[0] if row else self.db.execute(
                f"INSERT INTO {table}({','.join(of)}) VALUES({','.join('?' * len(of))})", tuple(of.values())).lastrowid
        return self._ids[at]

    def forget_labels(self) -> None:
        """So that they can be put on again from the lists, in the order it was done the first time."""
        self.db.executescript("BEGIN; DELETE FROM labelled; UPDATE label SET mails=0; UPDATE mail SET sent=0; COMMIT;")

    def label(self, id_: int, account: str, labels: list[str]) -> None:
        """Notes that an account held this email, and under which labels. Labels are only ever added."""
        row = self.db.execute("SELECT date, sent FROM mail WHERE id=?", (id_,)).fetchone()
        a = self._id("account", name=account)
        everything = self._id("label", account=a, name="")
        labels = shown_labels(labels)
        if labels == ["Trash"] and self.db.execute("SELECT 1 FROM labelled WHERE label=? AND date=? AND mail=?",
                                                   (everything, row["date"], id_)).fetchone():
            return                                                   # thrown away online after it was archived: that says nothing here
        for label in (everything, *(self._id("label", account=a, name=x) for x in labels)):
            if self.db.execute("INSERT OR IGNORE INTO labelled VALUES(?,?,?)", (label, row["date"], id_)).rowcount:
                self.db.execute("UPDATE label SET mails=mails+1 WHERE id=?", (label,))
        if "Sent" in labels and not row["sent"]:
            self.db.execute("UPDATE mail SET sent=1 WHERE id=?", (id_,))


def hash_on_disk(full: str) -> bytes:
    """The SHA-256 of a file as the disk has it, not as the system still remembers it."""
    h = hashlib.sha256()
    with open(full, "rb", buffering=0) as f:
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        while block := f.read(1 << 20):
            h.update(block)
    return h.digest()


# --------------------------------------------------------------------- the plain lists ---

COLUMNS = ("result", "date (UTC)", "from", "to", "subject", "labels", "file", "fingerprint", "found in")
NEW, HELD, AGAIN, SPAM, UNREADABLE = "new", "already held", "twice in this export", "spam, left out", "not readable"


_FORMULA = re.compile(r"('*)[=+@\t\r-]")


def _cell(value: str) -> str:
    """So that a spreadsheet does not take a subject for a formula."""
    return "'" + value if _FORMULA.match(value) else value


def _from_cell(value: str) -> str:
    m = _FORMULA.match(value)
    return value[1:] if m and m[1] else value


class List:
    """The list of one import: one line for every email in the export."""

    def __init__(self, full: str):
        os.makedirs(os.path.dirname(full), exist_ok=True)
        self._f = open(full, "w", encoding="utf-8-sig", newline="", errors="replace")
        self._csv = csv.writer(self._f)
        self._csv.writerow(COLUMNS)

    def add(self, result: str, date: int, head, labels: list[str], path: str, key: bytes, where: str) -> None:
        sender, to = (in_full(message.people(head, name)) for name in ("from", "to"))
        subject = message.decode_words(str(head.get("subject") or ""))[:1000]
        made = ",".join('"' + x.replace('"', '""') + '"' if re.search(r'[",]', x) else x for x in labels)
        self._csv.writerow((result, time.strftime("%Y-%m-%d %H:%M", time.gmtime(date)) if date else "", _cell(sender), _cell(to),
                            _cell(subject), _cell(made), path, key.hex(), _cell(where)))

    def flush(self) -> None:
        self._f.flush()

    def close(self) -> None:
        self._f.close()


def read_list(full: str):
    """(fingerprint, labels, file) of every email a list says the archive holds."""
    csv.field_size_limit(10_000_000)
    with open(full, encoding="utf-8-sig", newline="", errors="replace") as f:
        rows = csv.DictReader(f)
        while True:
            try:
                row = next(rows)
            except StopIteration:
                return
            except csv.Error:                                        # a line that somebody altered: the others still count
                continue
            if row.get("result") in (NEW, HELD, AGAIN) and re.fullmatch(r"[0-9a-f]{64}", row.get("fingerprint") or ""):
                yield bytes.fromhex(row["fingerprint"]), exports.split_labels(_from_cell(row.get("labels") or "")), row.get("file") or ""


def write_summary(full: str, summary: dict) -> None:
    part = full + ".part"
    with open(part, "w", encoding="utf-8") as f:
        json.dump(summary | {"program": f"Email Archive {VERSION}"}, f, indent=1, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(part, full)


def write_read_me(mail: str) -> None:
    full = os.path.join(mail, "READ ME FIRST.txt")
    if not os.path.exists(full):
        with open(full, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(READ_ME)
