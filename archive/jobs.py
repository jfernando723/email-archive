"""An import, a rebuild of the index, a check of the files: each a program of its own.

    python3 -m archive.jobs import <mark of the export>
    python3 -m archive.jobs rebuild
    python3 -m archive.jobs check

Each runs at low priority and ends when it is done, so its memory is given back. How far it is
goes to its standard output, one line of JSON at a time, for server.py. What happened goes to
the container's log. Being stopped in the middle does no harm: whatever was not finished is
done again, and an email that is already there is recognised.
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import re
import signal
import sqlite3
import sys
import time

from . import exports, message, store, textof

EXPORTS, MAIL, INDEX = (os.environ.get(k, v) for k, v in
                        (("ARCHIVE_EXPORTS", "/exports"), ("ARCHIVE_MAIL", "/mail"), ("ARCHIVE_INDEX", "/index")))
BATCH_MAILS, BATCH_BYTES, BATCH_SECONDS = 1000, 100_000_000, 30


def log(text: str) -> None:
    print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "", text, file=sys.stderr, flush=True)


class Progress:
    """Says how far it is, twice a second at most."""

    def __init__(self, doing: str, **more):
        self.now = {"doing": doing, "done": 0, "total": 0, **more}
        self._said = 0.0

    def say(self, now: bool = False, **more) -> None:
        self.now.update(more)
        if now or time.monotonic() - self._said > 0.5:
            self._said = time.monotonic()
            print(json.dumps(self.now), flush=True)


class Batch:
    """Settles the archive every so many emails, bytes or seconds, whichever comes first."""

    def __init__(self, archive: store.Archive, also=lambda: None):
        self.archive, self.also = archive, also
        self._new()

    def _new(self) -> None:
        self.mails, self.bytes, self.since = 0, 0, time.monotonic()

    def add(self, size: int) -> None:
        self.mails, self.bytes = self.mails + 1, self.bytes + size
        if self.mails >= BATCH_MAILS or self.bytes >= BATCH_BYTES or time.monotonic() - self.since > BATCH_SECONDS:
            self.settle()

    def settle(self) -> None:
        self.also()
        self.archive.settle()
        self._new()


# ------------------------------------------------------------------------ an import ---

COUNTED = {store.NEW: "new", store.HELD: "held", store.AGAIN: "again", store.SPAM: "spam", store.UNREADABLE: "unreadable"}


def take_in(archive: store.Archive, export: exports.Export) -> dict:
    """Reads one export into the archive. Returns its summary."""
    began = time.time()
    before = archive.db.execute("SELECT id, list, summary FROM import WHERE mark=? ORDER BY id DESC", (export.mark,)).fetchone()
    if before and "finished" not in json.loads(before["summary"]):   # it was stopped in the middle: go on under the same name
        id_, name = before["id"], before["list"]
    else:
        stamp = time.strftime("%Y-%m-%d_%H%M%S", time.gmtime(began))
        name = f"{store.folder_name(export.account)}/{store.LISTS}/{stamp}_{store.folder_name(re.sub(r'[.](zip|tgz|tar[.]gz|tar|mbox)$', '', export.name, flags=re.I))}"
        id_, first, n = None, name, 1
        while os.path.exists(f"{MAIL}/{name}.csv") or archive.db.execute("SELECT 1 FROM import WHERE list=?", (name,)).fetchone():
            n += 1
            name = f"{first} ({n})"
    summary = {"account": export.account, "export": export.name, "mark": export.mark, "files": export.files[:200], "file_count": len(export.files),
               "size": export.size, "started": int(began), "read": 0, "new": 0, "held": 0, "again": 0, "spam": 0, "unreadable": 0}
    if id_ is None:
        id_ = archive.db.execute("INSERT INTO import(list, mark, summary) VALUES(?,?,?)", (name, export.mark, json.dumps(summary))).lastrowid
        archive.db.commit()
    log(f"import {id_} starts: {export.account} / {export.name}, {len(export.files)} file(s), {export.size / 1e6:.0f} MB")
    progress = Progress("checking", account=export.account, export=export.name)
    reader = exports.Reader(EXPORTS, export, lambda: progress.say(done=reader.done, total=reader.total))
    full, plain = os.path.join(MAIL, name), None
    try:
        reader.check()
        progress = Progress("importing", account=export.account, export=export.name)
        store.write_read_me(MAIL)
        plain = store.List(full + ".csv")
        _read(archive, reader, export.account, id_, summary, plain, progress)
    except exports.Damaged as e:
        summary["fault"] = str(e)
    finally:
        if plain:
            plain.close()
    archive.forget_what_was_found()
    archive.settle()
    summary["missing"] = export.missing
    summary["notes"] = ([f"Part {', '.join(export.missing)} of this export is not there"] if export.missing else []) + reader.notes
    summary["other"] = reader.other[:200]
    if reader.loose:
        summary["loose"] = True
    summary["finished"] = int(time.time())
    if plain:
        store.write_summary(full + ".json", summary)
    archive.db.execute("UPDATE import SET summary=? WHERE id=?", (json.dumps(summary), id_))
    archive.db.commit()
    log(f"import {id_} {'stopped: ' + summary['fault'] if 'fault' in summary else 'done'}: read {summary['read']}, new {summary['new']}, "
        f"already held {summary['held']}, twice in it {summary['again']}, spam left out {summary['spam']}, "
        f"not readable {summary['unreadable']}, {time.time() - began:.0f} s")
    return summary


def _read(archive: store.Archive, reader: exports.Reader, account: str, id_: int, summary: dict, plain: store.List, progress: Progress) -> None:
    seen: set[int] = set()                                           # emails met in this export, by the first half of their identity
    batch, bare = Batch(archive, plain.flush), 0
    for found in reader.emails():
        summary["read"] += 1
        result, row = store.UNREADABLE, None
        labels, spam = exports.labels_of(found)
        kept = message.as_kept(found.take(), found.from_mailbox_file)
        key, head = message.identity(kept), message.head_of(kept)
        if spam and not found.fault:
            result = store.SPAM
        elif not found.fault:
            known, row = int.from_bytes(key[:16], "big"), archive.held(key)
            if row:
                result = store.AGAIN if known in seen else store.NEW if row["added_by"] == id_ else store.HELD
                archive.mend(row, kept, key)
            else:
                whole = archive.keep(kept, key, account, found.date, id_)
                result, row = store.NEW, archive.held(key)
                if not whole:
                    summary["plain"] = summary.get("plain", 0) + 1
                    log(f"kept, but could not be taken apart: {row['path']}")
            seen.add(known)
            archive.label(row["id"], account, labels)
            bare += message.lacks_attachments(kept)
        plain.add(result + (f": {found.fault}" if found.fault else ""), row["date"] if row else message.when(head.get("date")) or found.date or 0,
                  head, labels, row["path"] if row else "", key, found.where)
        summary[COUNTED[result]] += 1
        batch.add(len(kept))
        kept = b""                                                   # before the next one is read: both may be large
        progress.say(done=reader.done, total=reader.total, **{k: summary[k] for k in ("read", *COUNTED.values())})
    batch.settle()
    if bare:
        reader.notes.append(f"{bare} email{'s' if bare > 1 else ''} came without attachments, because Mail had not fetched them to that Mac yet")


# ----------------------------------------------------------------------- the index ---

def _emails_in(account: str, faults: list[str] | None = None):
    """Every email file of an account, as a path below the mail folder, folder by folder.

    With `faults`, half-written ones are deleted, and folders that cannot be read are added to it.
    """
    waiting = [account]
    while waiting:
        folder = waiting.pop()
        below = []
        try:
            with os.scandir(os.path.join(MAIL, folder)) as found:
                entries = sorted(found, key=lambda e: e.name)
        except OSError:
            if faults is not None:
                faults.append(folder)
            continue
        for e in entries:
            if faults is not None and e.name.startswith(".") and e.name.endswith(".eml.part") and e.is_file(follow_symlinks=False):
                os.unlink(e.path)                                    # the power went in the middle of an import
            if e.name.startswith(".") or exports.skipped(e.name) or e.is_symlink():
                continue
            if e.is_dir():
                if not (folder == account and e.name == store.LISTS):
                    below.append(f"{folder}/{e.name}")
            elif e.name.lower().endswith(".eml"):
                yield f"{folder}/{e.name}"
        waiting += reversed(below)


def _accounts() -> list[str]:
    return sorted(e.name for e in os.scandir(MAIL) if e.is_dir() and not e.name.startswith(".") and not exports.skipped(e.name) and not e.is_symlink())


def find_files(archive: store.Archive, progress: Progress) -> list[str]:
    """Puts every email file that is not in the index yet in it. Returns those that are damaged or cannot be read."""
    faults, batch = [], Batch(archive)
    for account in _accounts():
        for path in _emails_in(account, faults):
            if not archive.db.execute("SELECT 1 FROM mail WHERE path=?", (path,)).fetchone():
                try:
                    whole = archive.take_in(path)
                except OSError:
                    whole = False
                if not whole:
                    faults.append(path)
                batch.add(0)
            progress.say(done=progress.now["done"] + 1)
    batch.settle()
    return faults


def label_the_rest(archive: store.Archive, names: dict[str, str]) -> None:
    """An email that is in no list, because somebody put its file there, belongs to the account whose folder it is in."""
    for id_, path in archive.db.execute("SELECT id, path FROM mail WHERE id NOT IN (SELECT mail FROM labelled)").fetchall():
        folder = path.split("/")[0]
        archive.label(id_, names.get(folder, folder), [])


def rebuild(archive: store.Archive) -> None:
    """Makes the index from the mail folder alone."""
    began, progress = time.time(), Progress("indexing")
    log("the search index is being made from the mail folder")
    progress.say(True, total=sum(1 for a in _accounts() for _ in _emails_in(a)))
    faults = find_files(archive, progress)
    archive.forget_labels()
    lists = [(name, account) for account in _accounts() if os.path.isdir(os.path.join(MAIL, account, store.LISTS))
             for name in os.listdir(os.path.join(MAIL, account, store.LISTS)) if name.endswith(".csv") and not name.startswith(".")]
    names: dict[str, str] = {}
    damaged = set(faults)
    archive.db.execute("DELETE FROM lost")
    for name, account in sorted(lists):                              # their names begin with when it was
        full = os.path.join(MAIL, account, store.LISTS, name)
        by = _summary(full[:-4] + ".json")
        names[account] = by.get("account", account)
        read = 0
        try:
            for key, labels, path in store.read_list(full):
                row = archive.held(key)
                if row:
                    archive.label(row["id"], names[account], labels)
                elif path not in damaged:
                    archive.db.execute("INSERT OR REPLACE INTO lost VALUES(?,?)", (key, path))
                read += 1
                progress.say()
        except OSError:
            read = 0
        if not read and sum(by.get(x, 0) for x in ("new", "held", "again")):
            faults.append(f"{account}/{store.LISTS}/{name}")
        if by:
            archive.db.execute("INSERT OR IGNORE INTO import(list, mark, summary) VALUES(?,?,?)",
                               (f"{account}/{store.LISTS}/{name[:-4]}", by.get("mark", ""), json.dumps(by)))
    label_the_rest(archive, names)
    archive.set("ready", int(time.time()))
    archive.set("damaged", json.dumps(faults[:1000]))
    archive.settle()
    lost = archive.db.execute("SELECT count(*) FROM lost").fetchone()[0]
    log(f"the search index is ready: {archive.db.execute('SELECT count(*) FROM mail').fetchone()[0]} emails, {time.time() - began:.0f} s"
        + (f", {len(faults)} damaged file(s) left out" if faults else "") + (f", {lost} email(s) not there" if lost else ""))


_SAID = {"account": str, "export": str, "mark": str, "files": list, "notes": list, "other": list} | dict.fromkeys(
    ("file_count", "size", "started", "finished", "read", *COUNTED.values()), int)


def _summary(full: str) -> dict:
    """What an import said when it was done, or nothing if somebody altered it: the page and the watcher count on every word of it."""
    try:
        with open(full, encoding="utf-8") as f:
            found = json.load(f)
        return found if all(isinstance(found[what], kind) for what, kind in _SAID.items()) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def check(archive: store.Archive) -> None:
    """Reads every email file and compares it with what was written."""
    began, last, checked = time.time(), 0, 0
    found = archive.db.execute("PRAGMA quick_check(1)").fetchone()[0]
    if found != "ok":
        raise sqlite3.DatabaseError(f"the index is corrupt: {found}")
    archive.db.execute("INSERT INTO words(words) VALUES('integrity-check')")
    total = archive.db.execute("SELECT count(*) FROM mail").fetchone()[0]
    progress = Progress("proving", total=total * 2)
    log(f"checking all {total} email files")
    while rows := archive.db.execute("SELECT id, path, hash FROM mail WHERE id>? ORDER BY id LIMIT 500", (last,)).fetchall():
        for row in rows:
            try:
                what = "" if store.hash_on_disk(os.path.join(MAIL, row["path"])) == row["hash"] else "damaged"
            except FileNotFoundError:
                what = "gone"
            except OSError:
                what = "damaged"
            if what:
                archive.db.execute("INSERT OR REPLACE INTO fault VALUES(?,?)", (row["id"], what))
            else:
                archive.db.execute("DELETE FROM fault WHERE mail=?", (row["id"],))
            checked += 1
            progress.say(done=checked)
        last = rows[-1]["id"]
        archive.db.commit()
    faults = find_files(archive, progress)
    label_the_rest(archive, {})
    archive.forget_what_was_found()
    archive.set("damaged", json.dumps(faults[:1000]))
    archive.set("checked", int(time.time()))
    archive.set("checked_mails", checked)
    archive.db.commit()
    log(f"checked {checked} email files in {time.time() - began:.0f} s: "
        f"{archive.db.execute('SELECT count(*) FROM fault').fetchone()[0]} gone or damaged")


# ----------------------------------------------------------------------- starting ---

def in_words(e: BaseException) -> str:
    """A fault as whoever set this up would say it."""
    if isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT) or "database or disk is full" in str(e):
        return "The disk is full."
    if isinstance(e, PermissionError) or isinstance(e, OSError) and e.errno == errno.EROFS:
        place, name = next(((f"EmailArchive/{x}", os.path.relpath(str(e.filename), root)) for x, root in (("exports", EXPORTS), ("mail", MAIL))
                            if str(e.filename or "").startswith(root)), ("EmailArchive", str(e.filename or "a folder in it")))
        return f"{place}: {name} may not be {'read' if place.endswith('exports') else 'written'}. See to the permissions of that folder."
    if isinstance(e, MemoryError):
        return "The memory was not enough."
    return f"{type(e).__name__}: {e}" if not isinstance(e, store.NotWhole) else str(e)


BROKEN = 5                                                           # what a job ends with when the index has to be made again


def main(args: list[str]) -> int:
    what = args[0]
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))          # so that what is half written is taken back
    os.nice(10)
    textof.goes_first(500)
    with open(os.path.join(INDEX, "lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log(f"{what} did not start: another job is still running")
            return 3
        if what == "rebuild" and store.state(INDEX) == "none":
            store.forget_index(INDEX)
        archive = store.Archive(MAIL, INDEX)
        try:
            if what == "rebuild":
                rebuild(archive)
            elif what == "check":
                check(archive)
            else:
                export = next((e for e in exports.find(EXPORTS)[0] if e.mark == args[1]), None)
                if export is None:
                    log("the export was changed or taken away before it could be read")
                    return 4
                take_in(archive, export)
            archive.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            return 0
        except BaseException as e:                                   # said plainly on the page, in full in the log
            archive.give_up()
            if isinstance(e, SystemExit):
                log(f"{what} was stopped, and goes on another time")
                raise
            print(json.dumps({"fault": in_words(e)}), flush=True)
            log(f"{what} stopped: {in_words(e)}")
            if store.is_broken(e):
                return BROKEN
            raise
        finally:
            archive.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
