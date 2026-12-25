"""Finding and reading what Google, Apple and Mail on a Mac export.

    exports/ann@example.com/takeout-20261224T101500Z-001.zip    one folder for each email address,
    exports/ann@example.org/iCloud Mail.zip                     and the exports as they were downloaded

Read as they are, without unpacking anything to the disk: .zip and .tgz (also one inside the
other), .mbox, the "Name.mbox" folders Mail on a Mac makes, .eml, and Mail's own .emlx.
"""

from __future__ import annotations

import contextlib
import csv
import gzip
import hashlib
import lzma
import os
import re
import tarfile
import zipfile
import zlib
from dataclasses import dataclass, field

from . import message

LARGEST = 100_000_000                                                # bytes of one email; Google's own limit is half of it
BLOCK = 1 << 20
PACKED = (".zip", ".tgz", ".tar.gz", ".tar")
IGNORED = {"@eadir", "#recycle", "#snapshot", "__macosx", ".ds_store", "desktop.ini", "thumbs.db", ".localized", ".trash", ".trashes",
           ".appledouble", ".temporaryitems", ".spotlight-v100", ".fseventsd", ".apdisk", ".documentrevisions-v100"}
HOLE = bytes(4096)                                                   # so many zeros in a row are no email: a copy that failed leaves them
SINGLE = "Single emails"                                             # what loose email files in an account's folder are called together
# Files that may hold emails, but are not read here: other packers, Outlook, a mailbox cut up by hand, and downloads that never ended.
_NOT_READ = re.compile(r"(?i)\.(?:gz|bz2|xz|zst|7z|rar|tbz2?|txz|pst|ost|olm|dbx|mbx|msg|nsf|mbox\.\w+|crdownload|part|partial|download|opdownload)$")


class Damaged(Exception):
    """An export that cannot be read to its end. The text is for the Imports page."""


_CONTENT_FAULTS = (zipfile.BadZipFile, tarfile.TarError, gzip.BadGzipFile, zlib.error, lzma.LZMAError, EOFError, NotImplementedError, RuntimeError, ValueError)
_FAULTS = (*_CONTENT_FAULTS, OSError)


# ------------------------------------------------------------------------- finding ---

@dataclass
class Export:
    """One export: usually one file, or its numbered pieces, or one folder."""
    account: str
    name: str
    files: list[tuple[str, int, int]] = field(default_factory=list)  # (path from the exports folder, size, time changed)
    missing: list[str] = field(default_factory=list)                 # numbered pieces that are not there

    @property
    def mark(self) -> str:
        """Changes when anything about its files does."""
        return hashlib.sha256(repr(sorted(self.files)).encode("utf-8", "surrogateescape")).hexdigest()

    @property
    def size(self) -> int:
        return sum(size for _, size, _ in self.files)


def skipped(name: str, is_folder: bool = False) -> bool:
    """What systems leave lying about. A mailbox called ".NET" is none of that."""
    low = name.lower()
    return (low in IGNORED or low.startswith(("._", "~$", ".trash-"))
            or low.startswith(".") and not is_folder and not low.endswith((*PACKED, ".mbox", ".eml", ".emlx")))


class _TarMember(tarfile.TarInfo):
    """Python takes a .tar that is cut off or damaged between two files for a whole one. This does not."""

    @classmethod
    def fromtarfile(cls, tar):
        try:
            return super().fromtarfile(tar)
        except tarfile.EOFHeaderError:
            raise                                                    # the proper end
        except tarfile.HeaderError as e:
            raise tarfile.ReadError(f"its end is missing: {e}") from e


def _can_go_back(f) -> bool:
    try:
        return f.seekable()
    except AttributeError:                                           # a file in a .tgz
        return False


_GOOGLE = re.compile(r"^(takeout-\d{8}T\d{6}Z)[-_ ]?(.*?)(?:\.(?:zip|tgz|tar\.gz))?$", re.I)
_GOOGLES_PLACE = re.compile(r"(?:(\d+)-)?(\d{3,})")                  # "001", or "2-001"
_PART_OF = re.compile(r"^(.*?)[ _-]*\(?part[ _-]*(\d+)[ _-]*of[ _-]*(\d+)\)?(.*)$", re.I)
_ONCE_MORE = re.compile(r"[ _-]*(?:\(\d+\)|[ _-]\d{1,2})$")          # what a browser adds when it downloads a file again
_NUMBERED = re.compile(r"^(.*?)[-_. ](\d{3})(\.[a-z.]+)?$", re.I)
_UNPACKED = re.compile(r"^takeout(?:[ _-]?\(?\d+\)?)?$", re.I)       # what a Mac makes of Google's .zip files


def _set_of(name: str) -> tuple[str, tuple, int]:
    """Which export a file or folder belongs to, its place in it, and how many there should be (0: unknown)."""
    m = _GOOGLE.match(name)
    if m:
        place = _GOOGLES_PLACE.fullmatch(m[2]) or _GOOGLES_PLACE.fullmatch(_ONCE_MORE.sub("", m[2]))
        return m[1], (int(place[1] or 0), int(place[2])) if place else (), 0
    m = _PART_OF.match(name)
    if m:
        rest = _ONCE_MORE.sub("", re.sub(r"\.(zip|tgz|tar\.gz)$", "", m[4], flags=re.I))
        return (m[1] + rest).strip() or name, (int(m[2]),), int(m[3])
    if _UNPACKED.match(name):
        return "Takeout", tuple(int(n) for n in re.findall(r"\d+", name)), 0
    m = _NUMBERED.match(name)
    if m:
        return m[1] + (m[3] or ""), (int(m[2]),), 0
    return name, (), 0


def _all_files(root: str, below: str) -> list[tuple[str, int, int]]:
    """Every file under a folder, as (path from root, size, time changed). Links are not followed."""
    out, waiting = [], [below]
    while waiting:
        folder = waiting.pop()
        with os.scandir(os.path.join(root, folder)) as entries:
            for e in entries:
                if e.is_symlink() or skipped(e.name, e.is_dir()):
                    continue
                path = os.path.join(folder, e.name)
                if e.is_dir():
                    waiting.append(path)
                elif e.is_file():
                    s = e.stat()
                    out.append((path, s.st_size, s.st_mtime_ns))
    return out


def find(root: str) -> tuple[list[Export], list[str]]:
    """The exports there are now, and the names of files that are not in any account's folder."""
    found: list[Export] = []
    outside: list[str] = []
    for account in sorted(os.listdir(root)):
        folder = os.path.join(root, account)
        if os.path.islink(folder) or skipped(account, os.path.isdir(folder)):
            continue
        if not os.path.isdir(folder):
            outside.append(account)
            continue
        sets: dict[str, list] = {}
        for name in os.listdir(folder):
            full = os.path.join(folder, name)
            is_folder = os.path.isdir(full)
            if not os.path.islink(full) and not skipped(name, is_folder):
                key, place, total = (SINGLE, (), 0) if not is_folder and name.lower().endswith((".eml", ".emlx")) else _set_of(name)
                sets.setdefault(key, []).append((place, name, total))
        for key, members in sorted(sets.items()):
            members.sort()
            export = Export(account, members[0][1] if len(members) == 1 else key)
            for _, name, _ in members:
                path = os.path.join(account, name)
                if os.path.isdir(os.path.join(root, path)):
                    export.files += sorted(_all_files(root, path), key=lambda f: in_order(f[0]))
                else:
                    s = os.stat(os.path.join(root, path))
                    export.files.append((path, s.st_size, s.st_mtime_ns))
            export.missing = _gaps(key, members)
            if export.files:
                found.append(export)
    return found, outside


def _gaps(key: str, members: list) -> list[str]:
    """Which numbered pieces of a set are missing, as far as the numbers tell."""
    if key == "Takeout":
        return []
    groups: dict[tuple, set[int]] = {}
    for place, _, _ in members:
        if place:
            groups.setdefault(place[:-1], set()).add(place[-1])
    out = []
    for group, there in sorted(groups.items()):
        last = max(max(total for _, _, total in members), max(there))
        before = f"{group[0]}-" if group and group[0] else ""
        out += [f"{before}{n:03}" if before else str(n) for n in range(1, last + 1) if n not in there] if last <= 999 else []
    return out


def in_order(path: str) -> list:
    """Sorts "part 2" before "part 10"."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in re.split(r"(\d+)", path)]


# ------------------------------------------------------------------------- reading ---

@dataclass
class Found:
    """One email in an export."""
    raw: bytes
    where: str                                                       # the file it was in
    folder: str = ""                                                 # the mailbox that file stands for, if any
    date: int | None = None                                          # from the mailbox file's own line
    from_mailbox_file: bool = False
    googles: bool = False                                            # that file was written by Google
    fault: str = ""                                                  # why it cannot be kept

    def take(self) -> bytes:
        """The email itself, handed over, so that a large one is not held here as well."""
        raw, self.raw = self.raw, b""
        return raw


TOO_LARGE = f"larger than {LARGEST // 1_000_000} MB"
_SEPARATOR = re.compile(rb"From (?:.*? )??(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),? [A-Z][a-z]{2} +\d{1,2} +\d{1,2}:\d\d(?::\d\d)?\b.*(?<!\d)\d{4}(?!\d).*")
_HEADER_LINE = re.compile(rb">?[!-9;-~]+[ \t]*:")
_USUAL_LINE = re.compile(rb"(?i)(?:from|to|cc|subject|date|received|return-path|message-id|mime-version|content-type|delivered-to|x-[!-9;-~]+)[ \t]*:")
AHEAD = 1000                                                         # bytes looked at after a separator


def _header_follows(after: bytes) -> bool:
    """Whether header lines come next. An empty line, or one or two of something else, may stand before them."""
    if _HEADER_LINE.match(after):
        return True
    for line in after.lstrip(b"\r\n").split(b"\n")[:4]:
        if _USUAL_LINE.match(line):
            return True
        if not line.strip():
            break
    return False


def _shape(line: bytes) -> bytes:
    """What a separator looks like, whoever it names: "From a@b Mo Jan  5 10:00:00 2015" is "a a 9 9:9:9 9"."""
    _, who, rest = (*line.split(None, 2), b"", b"")[:3]
    return b" ".join(re.sub(rb"[A-Za-z\x80-\xff]+", b"a", re.sub(rb"\d+", b"9", rest)).split()) or (b"@" if b"@" in who else b"?")


def begins_mailbox(first: bytes) -> bool:
    """Whether a file that begins like this is a mailbox file, or a new one rather than the next piece of the one before."""
    line, _, after = first.partition(b"\n")
    return line.startswith(b"From ") and len(line) < AHEAD and _header_follows(after[:AHEAD])


class _Mailbox:
    """Cuts a mailbox file into its emails. It may come in pieces, cut anywhere.

    Emails begin after a line like "From ann@example.com Fri Mar  7 14:32:00 2014", the separator. Not
    every such line is one: it can also stand in the text of an email. What is in doubt is left where it
    is, and counted, so that it can be told.
    """

    def __init__(self, where: str, folder: str):
        self.where, self.folder = where, folder
        self.buf = bytearray()
        self.look_from = 0                                           # nothing before this can be a new separator
        self.line = b""                                              # the separator of the email that is being collected
        self.googles = False                                         # its separators have Google's own form
        self.strange = b""                                           # they have a form that is not known here: this one
        self.head_of_large = b""
        self.before_first = 0                                        # bytes that belong to no email
        self.in_doubt = 0                                            # lines that look like a separator, and were not taken for one
        self.found = 0
        self.loose = False                                           # it is not packed, so there is no checksum that tells whether it is whole
        self.name, self.numbers = "", [0]                            # what its pieces are called, and their numbers so far

    def _separator_at(self, at: int, last: bool) -> int | None:
        """Where the email after the separator at `at` begins, 0 if it is no separator, None if more must be read first."""
        stop = self.buf.find(b"\n", at, at + AHEAD)
        if not last and len(self.buf) < (stop + 1 or at) + AHEAD:
            return None
        if stop < 0:
            return 0
        line, after = bytes(self.buf[at:stop]).rstrip(b"\r"), bytes(self.buf[stop + 1:stop + 1 + AHEAD])
        if _SEPARATOR.fullmatch(line):
            if _HEADER_LINE.match(after) if self.googles else _header_follows(after):
                if not self.googles or b"@xxx " in line:
                    return stop + 1
            self.in_doubt += 1
        elif not self.line and not at and not self.before_first and _header_follows(after):
            self.strange = _shape(line)                              # the very first line of the file: it can be nothing else
            return stop + 1
        elif self.strange and _shape(line) == self.strange and _HEADER_LINE.match(after) and bytes(self.buf[max(at - 3, 0):at]).endswith((b"\n\n", b"\n\r\n")):
            return stop + 1
        return 0

    def feed(self, block: bytes, last: bool = False):
        if not self.buf and not self.line and not self.before_first:
            block = block.lstrip(b"\xef\xbb\xbf\r\n")
        self.buf += block
        while True:
            if not self.look_from and self.buf.startswith(b"From "):
                at = 0
            else:
                at = self.buf.find(b"\nFrom ", self.look_from) + 1
                if not at:
                    self.look_from = max(len(self.buf) - 6, self.look_from)
                    break
            start = self._separator_at(at, last)
            if start is None:                                        # the block ends too soon to tell
                self.look_from = max(at - 1, 0)
                break
            if not start:
                self.look_from = max(at, 1)                          # 1, not 0: the first line is not looked at again
                continue
            line = bytes(self.buf[at:start]).rstrip(b"\r\n")
            yield from self._email(at)
            if not self.line:
                self.googles = b"@xxx " in line
            self.line, self.head_of_large = line, b""
            del self.buf[:start - at]
            self.look_from = 1 if self.buf.startswith(b"From ") else 0      # a header may begin like this only if it is "From :"
        if len(self.buf) > LARGEST + BLOCK or self.head_of_large or not self.line and len(self.buf) > BLOCK:
            self._drop()

    def _drop(self) -> None:
        """Lets go of what is no email, or one too large to keep, except for its first lines."""
        if self.line and not self.head_of_large:
            self.head_of_large = bytes(self.buf[:100_000])
        gone = max(self.look_from - 4, 0)
        self.before_first += 0 if self.line else gone
        del self.buf[:gone]
        self.look_from -= gone

    def _email(self, end: int):
        """What was collected up to there, taken out of the buffer. Nothing else holds on to it: it may be large."""
        if not self.line:
            self.before_first += len(bytes(self.buf[:end]).strip())
            del self.buf[:end]
            return
        large = self.head_of_large or end > LARGEST
        with memoryview(self.buf) as whole:
            found = [Found(self.head_of_large or bytes(whole[:100_000 if large else end]), self.where, "" if self.googles else self.folder,
                           message.separator_date(self.line), True, self.googles, TOO_LARGE if large else "")]
        del self.buf[:end]
        if found[0].raw.strip():
            self.found += 1
            yield found.pop()

    def end(self):
        yield from self.feed(b"", last=True)
        yield from self._email(len(self.buf))
        self.buf.clear()


_NO_NAME = {"", "messages", "message", "mail", "mails", "email", "emails", "icloud mail", "takeout", "data", "attachments"}
_NOISE = {"table_of_contents", "archive_browser.html", "info.plist"}


def _folder_of(path: str) -> str:
    """The mailbox a file stands for: "Family" for Family.mbox, Family.mbox/mbox and Family/123.eml."""
    parts = path.replace("\\", "/").split("/")
    for p in reversed(parts):
        if p.lower().endswith(".mbox"):
            return p[:-5]
    for p in reversed(parts[1:-1]):                                  # the first is the export itself
        if p.lower() not in _NO_NAME and not p.isdigit() and not p.lower().endswith(PACKED):
            return p
    return ""


def _first_of(paths: list[str]) -> str:
    return paths[0] + (f" and {len(paths) - 1} more" if len(paths) > 1 else "")


def _readable(name: str) -> str:
    """A file name in letters that can be written down. Old programs put some in archives that are in no alphabet anyone names."""
    try:
        name.encode("utf-8")
        return name
    except UnicodeEncodeError:
        return message.as_text(name.encode("utf-8", "surrogateescape"))


class Reader:
    """Goes through one export. `done` says how many bytes of it have been read, of `total`."""

    def __init__(self, root: str, export: Export, tick=lambda: None):
        self.root, self.export, self.tick = root, export, tick
        self.total, self.done = export.size, 0
        self.other: list[str] = []                                   # files in it that hold no email
        self.notes: list[str] = []                                   # what whoever put it there should know
        self.loose = False                                           # emails in it were not packed: no checksum proves that all was copied
        self._cut: list[str] = []                                    # single emails whose end is missing
        self._not_read: list[str] = []                               # files that may hold emails, of a kind that is not read here
        self._open: dict[str, _Mailbox] = {}                         # mailbox files that may go on in another piece
        self._numbers: dict[str, set[int]] = {}                      # the numbers of Google's pieces
        self._outer, self._before, self._name = None, 0, ""

    def _files(self):
        """Every file of the export, opened, with progress kept."""
        self.done = 0
        for path, size, _ in self.export.files:
            self._before, self._name = self.done, os.path.basename(path)
            with open(os.path.join(self.root, path), "rb") as f:
                self._outer = f
                yield f, os.path.relpath(path, self.export.account)
            self.done = self._before + size
            self.tick()

    def _moved(self) -> None:
        self.done = max(self.done, self._before + self._outer.tell())
        self.tick()

    @contextlib.contextmanager
    def _in_words(self):
        """Whatever goes wrong while the export is read is said as Damaged."""
        try:
            yield
        except FileNotFoundError as e:
            raise Damaged(f"{self._name} was taken away while it was being read") from e
        except PermissionError as e:
            raise Damaged(f"{self._name} may not be read: see to its permissions") from e
        except _FAULTS as e:
            raise Damaged(f"{self._name} is damaged, or was not copied to its end ({e or type(e).__name__})") from e

    # ---- first: is all of it there, and whole?

    def check(self) -> None:
        """Reads every packed file to its end, which compares its checksums. Raises Damaged."""
        with self._in_words():
            for f, path in self._files():
                if path.lower().endswith((".tgz", ".tar.gz")):       # tarfile does not look at the checksum
                    with gzip.GzipFile(fileobj=f) as whole:
                        while whole.read(BLOCK):
                            self._moved()
                elif path.lower().endswith(PACKED):
                    for member, _ in self._members(f, path, all_of_it=True):
                        while member.read(BLOCK):
                            self._moved()

    def _members(self, f, path: str, all_of_it: bool = False):
        """The files packed in one, opened one after the other, with their names."""
        self._name = os.path.basename(path)
        if path.lower().endswith(".zip"):
            with zipfile.ZipFile(f) as z:
                members = [i for i in z.infolist() if not i.is_dir()]
                if f is self._outer:                                 # one inside another can only be read in its own order
                    members.sort(key=lambda i: in_order(i.filename))
                for info in members:
                    if info.flag_bits & 1:
                        raise Damaged(f"{self._name} is locked with a password")
                    if all_of_it or self._wanted(info.filename):
                        with z.open(info) as member:
                            yield member, info.filename
        else:
            packed = path.lower().endswith((".tgz", ".tar.gz"))      # tarfile by itself stops after the first of several streams
            with tarfile.open(fileobj=gzip.GzipFile(fileobj=f) if packed else f, mode="r|" if packed else "r|*", tarinfo=_TarMember) as t:
                for info in t:
                    if info.isfile() and (all_of_it or self._wanted(info.name)):
                        yield t.extractfile(info), _readable(info.name)

    def _wanted(self, path: str) -> bool:
        return not any(p.startswith("._") or p.lower() in IGNORED for p in path.replace("\\", "/").split("/"))

    # ---- then: the emails in it

    def emails(self):
        with self._in_words():
            for f, path in self._files():
                yield from self._file(f, path)
            for name in list(self._open):
                yield from self._finish(self._open.pop(name))
            for name, there in self._numbers.items():
                begin = min((n for n in there if n), default=1) if 0 in there else 1     # the first one may have no number
                gone = [f"{n:03}" for n in range(begin, max(there)) if n not in there]
                if gone:
                    self.notes.append(f"{name}: piece {', '.join(gone)} is not there")
            if self._cut:
                self.notes.append(f"{_first_of(self._cut)} may have been cut off when it was copied: the end of the email is not there")
            if self._not_read:
                self.notes.append(f"{_first_of(self._not_read)} may hold emails, but cannot be read here: only .zip, .tgz, .mbox, .eml and .emlx can")

    def _file(self, f, path: str):
        low = path.lower()
        name = low.rsplit("/", 1)[-1]
        if low.endswith(PACKED):
            if low.endswith(".zip") and not _can_go_back(f):
                self.notes.append(f"{path} was not read: a .zip inside a .tgz. Unpack the .tgz first")
                return
            yield from self._packed(f, path)
        elif low.endswith(".mbox") or name == "mbox":
            yield from self._mailbox(f, path)
        elif low.endswith((".eml", ".emlx")):
            yield self._one(f, path)
        elif "." not in name and name not in _NOISE and _can_go_back(f) and begins_mailbox(f.read(2 * AHEAD)):
            f.seek(0)
            yield from self._mailbox(f, path)
        elif name not in _NOISE:
            self.other.append(path)
            if _NOT_READ.search(name):
                self._not_read.append(path)
        self._moved()

    def _packed(self, f, path: str):
        """The emails in a packed file. One that lies in another and cannot be read must not keep the rest from being read."""
        name = self._name
        try:
            for member, inside in self._members(f, path):
                yield from self._file(member, f"{path}/{inside}")
        except Damaged as e:
            if f is self._outer:
                raise
            self.notes.append(f"{path} was not read: {e}")
        except _CONTENT_FAULTS as e:
            if f is self._outer:
                raise
            self.notes.append(f"{path} is damaged, so it was not read, or not to its end ({e or type(e).__name__})")
        self._name = name

    def _one(self, f, path: str) -> Found:
        raw = f.read(LARGEST + 1)
        folder, loose = _folder_of(path), f is self._outer
        self.loose |= loose
        if len(raw) > LARGEST:
            return Found(raw[:100_000], path, folder, fault=TOO_LARGE)
        if path.lower().endswith(".emlx"):
            if path.lower().endswith(".partial.emlx"):
                return Found(raw[:100_000], path, folder, fault="only a part of it was on that Mac")
            size, _, rest = raw.partition(b"\n")                      # how long the email is, the email, and Mail's own notes on it
            if size.strip().isdigit() and re.match(rb"\s*(?:<\?xml|<!DOCTYPE|<plist|$)", rest[int(size):int(size) + 100]) and len(rest) >= int(size):
                raw = rest[:int(size)]
            else:
                raw = rest if size.strip().isdigit() else raw
                self.notes.append(f"{path} is not as Mail writes it, so its email may be cut off")
        elif loose and (HOLE in raw or message.is_cut_off(raw)):
            self._cut.append(path)
        return Found(raw, path, folder, fault="" if raw.strip() else "empty")

    def _mailbox(self, f, path: str):
        name, first = os.path.basename(path), f.read(BLOCK)
        m = _NUMBERED.match(name) if name.lower() != "mbox" else None
        key, number = (m[1] + (m[3] or ""), int(m[2])) if m else (name, 0)
        box, fresh = self._open.pop(key, None), begins_mailbox(first.lstrip(b"\xef\xbb\xbf\r\n"))
        if box and (fresh or m and box.numbers[-1] not in (0, number - 1)):
            if not fresh:
                self.notes.append(f"{key}: piece {box.numbers[-1] + 1:03} is missing, so the email that was cut there is incomplete")
            yield from self._finish(box)
            box = None
        if not box:
            box = _Mailbox(path, _folder_of(path))
            box.numbers.clear()
        box.where, box.name = path, key                              # a piece goes on where the one before it stopped
        box.numbers.append(number)
        hole, box.loose = False, f is self._outer
        self.loose |= box.loose
        while first:
            hole = hole or box.loose and HOLE in first
            yield from box.feed(first)
            self._moved()
            first = f.read(BLOCK)
        if hole:
            self.notes.append(f"{path} has holes in it: it was not copied well. Copy it again")
        if m or box.googles:
            self._open[key] = box
        else:
            yield from self._finish(box)

    def _finish(self, box: _Mailbox):
        if box.line and (box.buf[-1:] not in (b"\n", b"") or box.loose and message.is_cut_off(box.buf)):
            self.notes.append(f"{box.where} ends in the middle of an email, so its last one may be cut off")
        yield from box.end()
        if box.googles:
            self._numbers.setdefault(box.name, set()).update(box.numbers)
        if not box.line:
            self.notes.append(f"{box.where} holds no emails that can be made out")
        elif box.before_first:
            self.notes.append(f"{box.where} begins in the middle of an email: a piece before it is missing")
        if box.strange:
            self.notes.append(f"{box.where} is not divided the way Google and Apple do it. {box.found} emails were made out: see whether that is about right")
        if box.in_doubt:
            self.notes.append(f"{box.where}: {box.in_doubt} line{'s look' if box.in_doubt > 1 else ' looks'} like the beginning of another email. "
                              "What follows was left in the email before")


SPAM = {"spam", "junk", "junk e-mail", "junk email", "junk mail", "bulk mail", "[gmail]/spam"}


def labels_of(found: Found) -> tuple[list[str], bool]:
    """The folders or labels an email was under, and whether it was spam there."""
    line = message.gmail_labels(found.raw) if found.from_mailbox_file else None
    googles = split_labels(line) if line is not None else []
    if found.googles:                                                # there, "Junk" is a label somebody made
        return googles, any(x.lower() == "spam" for x in googles)
    folder = " ".join(found.folder.split())[:200]
    return list(dict.fromkeys([folder] * bool(folder) + googles)), folder.lower() in SPAM


def split_labels(line: str) -> list[str]:
    """Google writes labels with commas between them, and a label that holds a comma in quotes."""
    try:
        row = next(csv.reader([" ".join(line.split())], skipinitialspace=True), [])
    except csv.Error:
        row = line.split(",")
    return list(dict.fromkeys(" ".join(x.split())[:200] for x in row if x.strip()))
