"""The words inside an attachment, for searching. Never shown to anyone, so it only has to be findable.

Attachments come from strangers. The office formats are read here, in Python, with a limit on
how much is unpacked. PDFs go to pdftotext, a program of its own that may use so much time and
memory and no more, cannot write to any file, and whose failure means only that a PDF is not
searchable. Pictures and scanned pages have no words to find.
"""

from __future__ import annotations

import io
import os
import re
import resource
import subprocess
import zipfile
import zlib

from . import message

MOST = 1_000_000                                                     # letters kept of one attachment
MOST_UNPACKED = 60_000_000                                           # bytes of one office file
PDF_SECONDS = 30
PDF_MEMORY = 300_000_000

_PLAIN = {"txt", "text", "csv", "tsv", "log", "md", "ics", "vcf", "vcs", "json", "xml", "srt", "tex", "ini", "conf", "yml", "yaml"}
_PAGES = {"html", "htm", "xhtml", "mht"}
_OFFICE = {"docx", "docm", "dotx", "xlsx", "xlsm", "pptx", "pptm", "ppsx", "odt", "ods", "odp", "ott"}
_OLD_OFFICE = {"doc", "dot", "xls", "ppt", "pps", "wps", "msg", "pub"}
_BY_TYPE = {"application/pdf": "pdf", "application/x-pdf": "pdf", "text/plain": "txt", "text/csv": "txt", "text/calendar": "txt",
            "text/vcard": "txt", "text/x-vcard": "txt", "text/html": "html", "text/rtf": "rtf", "application/rtf": "rtf",
            "application/msword": "doc", "application/vnd.ms-excel": "xls", "application/vnd.ms-powerpoint": "ppt",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
            "application/vnd.oasis.opendocument.text": "odt", "application/vnd.oasis.opendocument.spreadsheet": "ods",
            "application/vnd.oasis.opendocument.presentation": "odp"}


def words(name: str, kind: str, data: bytes) -> str:
    """What the attachment says, or "" if it cannot be told."""
    end = name.rpartition(".")[2].lower() if "." in name else ""
    what = _BY_TYPE.get(kind) or end
    if data[:5] == b"%PDF-" or b"%PDF-" in data[:1024]:
        what = "pdf"
    elif data[:4] == b"PK\x03\x04" and end in _OFFICE:
        what = end
    try:
        if what == "pdf":
            text = _pdf(data)
        elif what in _OFFICE:
            text = _office(data)
        elif what in _OLD_OFFICE:
            text = _office(data) if data[:4] == b"PK\x03\x04" else _rtf(data) if data[:5] == b"{\\rtf" else _runs(data)
        elif what == "rtf":
            text = _rtf(data)
        elif what in _PAGES:
            text = message.text_from_html(_decoded(data))
        elif what in _PLAIN:
            text = _decoded(data)
        else:
            return ""
    except (OSError, ValueError, KeyError, IndexError, EOFError, zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError,
            OverflowError, subprocess.SubprocessError):
        return ""
    return text[:MOST]


def _decoded(data: bytes) -> str:
    data = data[:MOST * 4]
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    return message.as_text(data.removeprefix(b"\xef\xbb\xbf"))


def goes_first(before: int) -> None:
    """Which program Linux ends when the memory runs out: the one with the highest number, up to 1000. The page itself has 0."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write(str(before))
    except OSError:                                                  # there is no such thing on a Mac
        pass


def _limits() -> None:
    os.nice(5)
    goes_first(1000)
    for what, most in ((resource.RLIMIT_CPU, PDF_SECONDS), (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_AS, PDF_MEMORY),
                       (resource.RLIMIT_CORE, 0), (resource.RLIMIT_NPROC, 0)):
        try:
            resource.setrlimit(what, (most, most))
        except (ValueError, OSError):                                # a Mac has no limit on memory
            pass


def _pdf(data: bytes) -> str:
    done = subprocess.run(["pdftotext", "-q", "-l", "400", "-enc", "UTF-8", "-nopgbrk", "-", "-"], input=data, capture_output=True,
                          timeout=PDF_SECONDS * 2, preexec_fn=_limits, env={"PATH": os.environ.get("PATH", ""), "HOME": "/nonexistent"})
    return done.stdout[:MOST * 4].decode("utf-8", "replace")


_OFFICE_TEXT = re.compile(r"^(word/(document|footnotes|endnotes|header\d*|footer\d*|comments)\.xml|xl/(sharedStrings|comments\d*)\.xml"
                          r"|xl/worksheets/sheet\d+\.xml|ppt/(slides|notesSlides)/[^/]+\.xml|content\.xml)$")
_BREAKS = re.compile(r"</(?:w:p|a:p|text:p|text:h|si|is|table:table-cell)>|<(?:w:tab|w:br|a:br|text:s|text:tab|text:line-break)\b[^<>]*>")
_NUMBERS = re.compile(r"<(?:v|f)>[^<]*")
AT_ONCE = 1 << 20


def _in_pieces(f, most: int):
    """The text of a file in pieces, none of which ends inside a tag."""
    rest, more = b"", True
    while more:
        block = f.read(min(AT_ONCE, most))
        most -= len(block)
        more, rest = bool(block), rest + block
        cut = rest.rfind(b"<") if more and len(rest) < 4 * AT_ONCE else len(rest)
        if cut > 0:
            yield rest[:cut].decode("utf-8", "replace")
            rest = rest[cut:]


def _office(data: bytes) -> str:
    out, size, left = [], 0, MOST_UNPACKED
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if not _OFFICE_TEXT.match(info.filename) or left <= 0:
                continue
            with z.open(info) as f:
                for text in _in_pieces(f, left):
                    if info.filename.startswith("xl/worksheets/"):   # numbers mean little without their format; typed text does
                        text = _NUMBERS.sub("", text) if "is>" in text else ""
                    out.append(message.unescape(re.sub(r"<[^<>]*>", "", _BREAKS.sub(" ", text))))
                    size += len(out[-1])
                    if size > MOST:
                        return "".join(out)
                left -= f.tell()
            out.append("\n")
    return "".join(out).strip()


_RUN_8 = re.compile(rb"[\x20-\x7e\xa0-\xff\t\r\n]{6,}")
_RUN_16 = re.compile(rb"(?:[\x20-\x7e\xa0-\xff\t\r\n]\x00){5,5000}")     # a longer one would need a great deal of memory in one go


def _runs(data: bytes) -> str:
    """The old office formats keep their text in plain runs. Anything readable is taken."""
    out: list[str] = []
    for runs, alphabet in ((_RUN_16, "utf-16-le"), (_RUN_8, "cp1252")):
        size, before = 0, -1
        for m in runs.finditer(data):
            text = m[0].decode(alphabet, "replace")
            if runs is _RUN_8 and not re.search(r"[A-Za-z]{3}", text[:MOST]):
                continue
            out += [text] if m.start() == before else ["\n", text]   # cut in two above, or another one
            size, before = size + len(text), m.end()
            if size > MOST // 2:
                break
    return "".join(out)


_RTF = re.compile(rb"\\'([0-9a-fA-F]{2})|\\u(-?\d+)[ ]?(?:\\'[0-9a-fA-F]{2}|\?)?|\\([a-zA-Z]+)(-?\d+)?[ ]?|\\([^a-zA-Z])|([{}])|[\r\n]+|([^\\{}\r\n]+)")
_RTF_ASIDE = {b"fonttbl", b"colortbl", b"stylesheet", b"info", b"pict", b"object", b"themedata", b"datastore", b"listtable", b"generator"}


def _rtf(data: bytes) -> str:
    out: list[str] = []
    depth, aside = 0, 0                                              # aside: the depth of a group that holds no text
    for m in _RTF.finditer(data[:MOST_UNPACKED]):
        code, uni, word, _, mark, brace, plain = m.groups()
        if brace == b"{":
            depth += 1
        elif brace == b"}":
            aside = 0 if depth == aside else aside
            depth -= 1
        elif aside:
            continue
        elif mark == b"*" or word in _RTF_ASIDE:
            aside = depth
        elif code:
            out.append(bytes([int(code, 16)]).decode("cp1252", "replace"))
        elif uni:
            out.append(chr(int(uni) % 65536) if not 0xD800 <= int(uni) % 65536 < 0xE000 else "")
        elif word in (b"par", b"line", b"tab", b"cell", b"row"):
            out.append("\n")
        elif mark in (b"\\", b"{", b"}"):
            out.append(mark.decode())
        elif plain:
            out.append(plain.decode("cp1252", "replace"))
    return "".join(out)
