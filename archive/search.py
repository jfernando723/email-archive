"""What someone types in the search box, turned into questions for the index.

All words must be there. A word also finds longer ones that begin with it; "in quotes" finds
exactly that. The rest is as in Gmail: from: to: subject: filename: has:attachment before:
after: label: OR, and a minus in front of what must not be there.
"""

from __future__ import annotations

import calendar
import datetime
import re
import sqlite3

COLUMNS = "m.id, m.date, m.sender, m.receivers, m.subject, m.preview, m.sent, m.files"
PAGE = 50
NOT_INSIDE = "{subject sender receivers files body}"

_NO_BLANKS = re.compile("([\u3005-\u3007\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003ffff])")
_TOKEN = re.compile(r'(-?)(?:([A-Za-z]+):)?("[^"]*"?|[^\s"]+)')
_FIELDS = {"from": "sender", "to": "receivers", "cc": "receivers", "bcc": "receivers", "subject": "subject",
           "filename": "files", "file": "files", "attachment": "files"}
_HAS = {"attachment": "", "attachments": "", "file": "", "files": "", "pdf": "pdf", "picture": "picture", "pictures": "picture",
        "photo": "picture", "photos": "picture", "image": "picture", "document": "document", "documents": "document",
        "spreadsheet": "sheet", "sheet": "sheet"}


def findable(text: str) -> str:
    """Chinese and Japanese are written without blanks. There every character is a word, so that a search finds what is in the middle."""
    return text if text.isascii() else _NO_BLANKS.sub(r" \1 ", text.encode("utf-8", "replace").decode())


def _day(text: str, minutes: int) -> tuple[int, int] | None:
    """"2014", "2014-03" or "2014-03-07" (also with / or .) as the seconds it begins and ends, where the reader is."""
    m = re.fullmatch(r"(\d{4})(?:[-/.](\d{1,2}))?(?:[-/.](\d{1,2}))?", text)
    if not m:
        return None
    y, mo, d = int(m[1]), int(m[2] or 1), int(m[3] or 1)
    try:
        first = datetime.date(y, mo, d)
        after = first + datetime.timedelta(days=1) if m[3] else datetime.date(y + mo // 12, mo % 12 + 1, 1) if m[2] else datetime.date(y + 1, 1, 1)
    except (ValueError, OverflowError):
        return None
    return calendar.timegm(first.timetuple()) + minutes * 60, calendar.timegm(after.timetuple()) + minutes * 60


class Asked:
    """A search, taken apart. `match` is for the index of words, `where` and `values` for the rest."""

    def __init__(self, text: str, minutes: int = 0):
        """`minutes`: how far the reader's clock is behind UTC, as a browser says it."""
        self.where: list[str] = []
        self.values: list = []
        groups: list[list[str]] = []                                 # every group must be there; inside one, any is enough
        never: list[str] = []
        join = False
        for m in _TOKEN.finditer(text[:1000]):
            minus, field, what = m[1], (m[2] or "").lower(), m[3]
            if what == "OR" and not minus and not field and groups:
                join = True
                continue
            quoted = what.startswith('"')
            what = what.strip('"')
            if self._other(field, what, minus, minutes):
                join = False
                continue
            if field not in _FIELDS and field:                       # "re:" and the like are ordinary words
                what, field = f"{m[2]}:{what}", ""
            if not any(c.isalnum() for c in what):
                continue
            part = '"' + findable(what) + '"'
            if not quoted and sum(c.isalnum() for c in what) > 2:
                part += " *"
            if field:
                part = f"{{{_FIELDS[field]}}} : {part}"
            if minus:
                never.append(part)
            elif join:
                groups[-1].append(part)
            else:
                groups.append([part])
            join = False
        must = " AND ".join(f"({' OR '.join(g)})" for g in groups)
        if must and never:
            must = f"({must}) NOT ({' OR '.join(never)})"
        elif never:
            self.where.append("m.id NOT IN (SELECT rowid FROM words WHERE words MATCH ?)")
            self.values.append(" OR ".join(never))
        self.match = must
        self.nothing = bool(text.strip()) and not must and not self.where

    def _other(self, field: str, what: str, minus: str, minutes: int) -> bool:
        """The conditions that are not about words. Says whether this was one."""
        if field == "has" and what.lower() in _HAS:
            kind = _HAS[what.lower()]
            test = "m.files > 0" if not kind else "EXISTS (SELECT 1 FROM attached a JOIN file f ON f.id = a.file WHERE a.mail = m.id AND f.kind = ?)"
            self.values += [kind] if kind else []
        elif field in ("before", "after", "on", "year") and _day(what, minutes):
            first, after = _day(what, minutes)
            if field == "before":
                test = "m.date > 0 AND m.date < ?"
                self.values.append(first)
            elif field == "after":
                test = "m.date >= ?"
                self.values.append(first)
            else:
                test = "m.date >= ? AND m.date < ?"
                self.values += [first, after]
        elif field in ("label", "in"):
            test = ("EXISTS (SELECT 1 FROM labelled x JOIN label n ON n.id = x.label WHERE x.mail = m.id AND n.name <> '' "
                    "AND lower(replace(n.name, ' ', '-')) = ?)")
            self.values.append(what.lower().replace(" ", "-"))
        else:
            return False
        self.where.append(f"NOT ({test})" if minus else test)
        return True


def _question(asked: Asked, label: int | None, year: str | None, minutes: int) -> tuple[str, list[str], list]:
    """The tables to look in, the conditions, and their values."""
    where, values = [], []
    if asked.match:
        tables = "words CROSS JOIN mail m INDEXED BY mail_dates ON m.id = words.rowid"
        where.append("words MATCH ?")
        values.append(asked.match)
        if label:
            tables += " CROSS JOIN labelled l ON l.label = ? AND l.date = m.date AND l.mail = m.id"
            values.insert(0, label)
    elif label:
        tables = "labelled l CROSS JOIN mail m ON m.id = l.mail"
        where.append("l.label = ?")
        values.append(label)
    else:
        tables = "mail m"
    by = "l.date" if label and not asked.match else "m.date"
    if year == "none":
        where.append(f"{by} = 0")
    elif year and _day(year, minutes):
        where.append(f"{by} >= ? AND {by} < ?")
        values += _day(year, minutes)
    return tables, where + asked.where, values + asked.values


def mails(db: sqlite3.Connection, asked: Asked, label: int | None = None, year: str | None = None, minutes: int = 0,
          after: tuple[int, int] | None = None, count: bool = False) -> tuple[list[dict], int | None]:
    """A page of emails, newest first, after a given (date, id). With count: also how many there are in all."""
    if asked.nothing:
        return [], 0
    tables, where, values = _question(asked, label, year, minutes)
    total = None
    if count:
        tables_ = "words" if where == ["words MATCH ?"] and not label else tables
        total = db.execute(f"SELECT count(*) FROM {tables_} WHERE {' AND '.join(where) or '1'}", values).fetchone()[0]
    d, i = ("l.date", "l.mail") if label and not asked.match else ("m.date", "m.id")
    if after:
        where, values = where + [f"({d}, {i}) < (?, ?)"], values + list(after)
    ids = [r[0] for r in db.execute(f"SELECT {i} FROM {tables} WHERE {' AND '.join(where) or '1'} ORDER BY {d} DESC, {i} DESC LIMIT {PAGE}", values)]
    marks = ",".join("?" * len(ids))
    by_id = {r["id"]: dict(r) for r in db.execute(f"SELECT {COLUMNS} FROM mail m WHERE m.id IN ({marks})", ids)}
    rows = [by_id[x] for x in ids]
    if asked.match and rows:                                         # which of them have it only inside an attachment?
        plain = {r[0] for r in db.execute(f"SELECT rowid FROM words WHERE words MATCH ? AND +rowid IN ({marks})",   # the + : go through once
                                          (f"{NOT_INSIDE} : ({asked.match})", *ids))}
        for r in rows:
            r["inside"] = r["id"] not in plain
    return rows, total


def years(db: sqlite3.Connection, asked: Asked, label: int | None = None, minutes: int = 0) -> list[tuple[str, int]]:
    """How many emails there are of each year, newest first. "none" stands for those without a date."""
    if asked.nothing:
        return []
    tables, where, values = _question(asked, label, None, minutes)
    by = "l.date" if label and not asked.match else "m.date"
    rows = db.execute(f"SELECT CASE {by} WHEN 0 THEN 'none' ELSE strftime('%Y', {by} - ?, 'unixepoch') END AS y, count(*) "
                      f"FROM {tables} WHERE {' AND '.join(where) or '1'} GROUP BY y", [minutes * 60] + values)
    return sorted(((y, n) for y, n in rows), key=lambda r: r[0] if r[0] != "none" else "", reverse=True)


def files(db: sqlite3.Connection, text: str = "", kind: str = "", after: tuple[int, int] | None = None,
          count: bool = False) -> tuple[list[dict], int | None]:
    """A page of attached files, each once however many emails it came with, newest first."""
    where, values = [], []
    if kind:
        where.append("kind = ?")
        values.append(kind)
    for word in text[:300].encode("utf-8", "replace").decode().split():
        where.append("name LIKE ? ESCAPE '\\'")
        values.append("%" + re.sub(r"([\\%_])", r"\\\1", word.strip('"')) + "%")
    total = db.execute(f"SELECT count(*) FROM file WHERE {' AND '.join(where) or '1'}", values).fetchone()[0] if count else None
    if after:
        where.append("(date, id) < (?, ?)")
        values += after
    rows = [dict(r) for r in db.execute(f"SELECT id, name, size, kind, date, mails FROM file WHERE {' AND '.join(where) or '1'} "
                                        f"ORDER BY date DESC, id DESC LIMIT {PAGE}", values)]
    for r in rows:                                                   # the newest email that has it: from there it is downloaded
        r.update(db.execute("SELECT a.mail, a.n, m.sender FROM attached a JOIN mail m ON m.id = a.mail WHERE a.file = ? "
                            "ORDER BY m.date DESC, m.id DESC LIMIT 1", (r["id"],)).fetchone() or {})
    return rows, total
