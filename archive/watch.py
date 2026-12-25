"""Looks into the exports folder once a minute, and starts the jobs: one at a time, each a program of its own."""

from __future__ import annotations

import collections
import json
import os
import signal
import subprocess
import sys
import threading
import time

from . import exports, store
from .jobs import BROKEN, EXPORTS, INDEX, MAIL, in_words, log

EVERY = 60                                                           # seconds between two looks
CHECK_EVERY, WHEN_SOMETHING_IS_WRONG = 30 * 86400, 86400 * 0.8          # then every night, so that what was put back is seen
NIGHT = range(1, 5)                                                  # hours, UTC
TRIES = 3


class Watch(threading.Thread):
    def __init__(self, every: float = EVERY):
        super().__init__(name="watch", daemon=True)
        self.every = every
        self.now: dict = {}                                          # the job that is running, and how far it is
        self.waiting: list[dict] = []                                # exports that are not read yet
        self.outside: list[str] = []                                 # files in no account's folder
        self.unsettled = False                                       # an account's last export is still there, and was damaged, had a part missing or no emails in it
        self.problem = ""                                            # something only a person can put right
        self.made_anew = 0                                           # changes when the index is thrown away
        self._again: set[str] = set()
        self._seen: dict[str, float] = {}                            # exports, and since when they have not changed
        self._failed: collections.Counter = collections.Counter()
        self._reasons: dict[str, str] = {}                           # why a job failed the last time
        self._broken = False                                         # the index is damaged
        self._still = ("", 0.0)
        self._poke, self._ending = threading.Event(), False
        self._job: subprocess.Popen | None = None

    # ---- for the page

    def read_again(self, mark: str) -> None:
        self._again.add(mark)
        self._failed.pop(mark, None)
        self._still = ("", 0.0)
        self._poke.set()

    def index_is_broken(self) -> None:
        self._broken = True
        self._poke.set()

    def stop(self) -> None:
        self._ending = True
        self._poke.set()
        if self._job and self._job.poll() is None:
            self._job.terminate()

    # ---- the round

    def run(self) -> None:
        while not self._ending:
            try:
                more = self.look()
            except Exception as e:                                   # whatever it is, the next look may find it gone
                if store.is_broken(e):
                    self._broken = True
                self.problem = in_words(e)
                log(f"looking for exports failed: {self.problem}")
                more = False
            if not more:
                self._poke.wait(self.every)
                self._poke.clear()

    def look(self) -> bool:
        """One look. Says whether there is more to do at once."""
        wrong = trouble()
        if wrong:
            self.problem = wrong
            return False
        if self._broken:
            log("the search index is damaged: it is made again")
            self._broken = False
            self.made_anew += 1
            store.forget_index(INDEX)
        if store.state(INDEX) != "ready":
            self.made_anew += 1
            if self._failed["index"] < TRIES:
                return self._run("rebuild", "index") and not self._ending
            self.problem = f"The search index could not be made. {self._reasons.get('index', '')} The emails themselves are safe.".replace("  ", " ")
            return False
        self.problem = f"The monthly check of the email files could not be done. {self._reasons['check']}" if self._failed["check"] >= TRIES else ""
        ready = self._look_for_exports()
        if ready:
            asked = ready.mark in self._again
            self._again.discard(ready.mark)                          # before it begins: somebody may ask once more meanwhile
            if not self._run("import", ready.mark, ready.mark) and asked:
                self._again.add(ready.mark)
            return not self._ending
        self._perhaps_check()
        return False

    def _look_for_exports(self) -> exports.Export | None:
        still = _outline(EXPORTS)
        if still == self._still[0] and time.monotonic() - self._still[1] < 1800:
            return None                                              # nothing new at the top, and all of it is read
        found, self.outside = exports.find(EXPORTS)
        db = store.reading(INDEX)
        read, last = set(), {}
        try:
            for r in db.execute("SELECT mark, summary FROM import ORDER BY id"):
                s = json.loads(r["summary"])
                if "finished" in s:
                    read.add(r["mark"])
                    last[s["account"]] = r["mark"] if s.get("fault") or s.get("missing") or not s["read"] else ""
        finally:
            db.close()
        self.unsettled = any(e.mark in last.values() for e in found)
        now, seen, waiting, first = time.monotonic(), {}, [], None
        for export in found:
            if export.mark in read and export.mark not in self._again:
                continue
            seen[export.mark] = self._seen.get(export.mark, now)
            quiet = now - seen[export.mark] >= self.every * 0.9 and export.mark in self._seen or export.mark in self._again
            failed = self._failed[export.mark] >= TRIES
            waiting.append({"account": export.account, "name": export.name, "files": len(export.files), "size": export.size,
                            "missing": export.missing, "mark": export.mark, "why": "failed" if failed else "next" if quiet else "arriving",
                            "reason": self._reasons.get(export.mark, "")})
            if quiet and not failed and first is None:
                first = export
        self._seen, self.waiting = seen, waiting
        self._still = (still, now) if not waiting else ("", 0.0)
        return first

    def _perhaps_check(self) -> None:
        if time.gmtime().tm_hour not in NIGHT:
            return
        db = store.reading(INDEX)
        try:
            last = max(store.get(db, "ready", 0), store.get(db, "checked", 0))
            every = WHEN_SOMETHING_IS_WRONG if store.anything_wrong(db) else CHECK_EVERY
        finally:
            db.close()
        if time.time() - last > every and self._failed["check"] < TRIES:
            self._run("check", "check")

    def _run(self, what: str, name: str, *more: str) -> bool:
        """Runs one job to its end. Says whether it went well."""
        self.now = {"doing": {"rebuild": "indexing", "check": "proving"}.get(what, "checking"), "done": 0, "total": 0}
        self.waiting = [w for w in self.waiting if w["mark"] != name]
        fault = ""
        with subprocess.Popen([sys.executable, "-m", "archive.jobs", what, *more], stdout=subprocess.PIPE, text=True,
                              cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) as self._job:
            for line in self._job.stdout:
                try:
                    said = json.loads(line)
                except ValueError:
                    continue
                fault = said.get("fault") or fault
                if not said.get("fault"):
                    self.now = said
        code, self._job, self.now = self._job.returncode, None, {}
        if code == BROKEN:
            self._broken = True
        if code and not self._ending and code != 4:                    # 4: the export was gone before it could be read
            self._failed[name] += 1
            self._reasons[name] = fault or ("The memory was not enough." if code == -signal.SIGKILL else "The log of the container says why.")
            log(f"{what} ended with {code}: {self._reasons[name]}")
            self._poke.wait(min(self.every, 60) * self._failed[name])
        elif not code:
            self._failed.pop(name, None)
            self._reasons.pop(name, None)
        return code == 0


def _outline(root: str) -> str:
    """What is at the top of each account's folder. Cheap, so that a quiet minute costs nothing."""
    out = []
    for account in sorted(os.scandir(root), key=lambda e: e.name):
        out.append((account.name, account.stat().st_mtime_ns))
        if account.is_dir() and not exports.skipped(account.name, True):
            out += sorted((e.name, e.stat().st_mtime_ns, e.stat().st_size) for e in os.scandir(account.path))
    return repr(out)


def trouble() -> str:
    """What is wrong with the folders this is given, in words for whoever set them up."""
    if not os.path.isdir(EXPORTS) or not os.access(EXPORTS, os.R_OK | os.X_OK):
        return "The folder EmailArchive/exports cannot be read. See to its permissions."
    if not os.path.isdir(MAIL) or not os.access(MAIL, os.R_OK | os.W_OK | os.X_OK):
        return "The folder EmailArchive/mail cannot be written. See to its permissions."
    if not os.access(INDEX, os.W_OK | os.X_OK):
        return "The place for the search index cannot be written."
    return ""
