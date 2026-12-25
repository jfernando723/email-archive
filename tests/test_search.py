"""What is typed in the search box, and what comes out."""

import contextlib
import random
import unittest

import samples
from support import Place, Test, google, mail, with_file

from archive import search, store

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class Searching(Test):
    @classmethod
    def setUpClass(cls):
        cls.p = Place()
        cls.p.put("ann/a.mbox", google(
            ("Inbox,Opened", mail("Dinner on Friday", "We meet at the harbour at seven. Bring the re:turn slip.\n", date="Fri, 07 Mar 2014 14:32:00 +0000")),
            ("Sent", mail("Re: Dinner on Friday", "Perfect, see you there. Friday dinner it is.\n", date="Sat, 08 Mar 2014 09:00:00 +0000", **{"from": "Bob Example <bob@example.org>", "to": "Ann Example <ann@example.com>"})),
            ("Inbox,Receipts", with_file("Invoice 2015-77", "terms.docx", DOCX, samples.docx("The warranty lasts two years"), "Thank you for buying the lamp.\n", date="Mon, 01 Jun 2015 10:00:00 +0000",
                                         **{"from": "Lamp Shop <orders@lamps.example>"})),
            ("Inbox,Travel plans", with_file("Café Zürich", "karte.png", "image/png", b"x" * 99, "Grüße vom See\n", date="Sat, 31 Dec 2016 23:30:00 +0000", **{"from": "=?utf-8?q?Jos=C3=A9?= <jose@es.example>"})),
            ("Inbox", mail("=?utf-8?b?5aSP44Gu5YaZ55yf?=", "海の写真を送ります\n", date="Wed, 09 Aug 2017 10:30:00 +0000", content_type="text/plain; charset=utf-8")),
            ("Inbox", mail("One o'clock", "it's one o'clock AND not two\n", date="Thu, 10 Aug 2017 10:30:00 +0000", cc="Harbour Office <office@harbour.example>"))))
        cls.p.put("ann/Work/note.eml", mail("Undated note", "The harbour lamp is broken. 50% of it. C:\\path_x\n", date=None))
        cls.p.take_in()
        cls.db = cls.p.db()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.p.close()

    def find(self, text, label=None, year=None, minutes=0):
        rows, total = search.mails(self.db, search.Asked(text, minutes), label, year, minutes, None, True)
        self.assertEqual(total, len(rows), text)
        self.assertEqual(sum(n for _, n in search.years(self.db, search.Asked(text, minutes), label, minutes)) if not year else total, total, text)
        self.assertEqual([r["date"] for r in rows], sorted((r["date"] for r in rows), reverse=True))
        return {r["subject"] for r in rows}

    FRIDAY, RE, INVOICE, CAFE, SUMMER, NOTE, CLOCK = "Dinner on Friday", "Re: Dinner on Friday", "Invoice 2015-77", "Café Zürich", "夏の写真", "Undated note", "One o'clock"
    ALL = {FRIDAY, RE, INVOICE, CAFE, SUMMER, NOTE, CLOCK}

    def test_what_is_found(self):
        for text, says in {
            "": self.ALL, "   ": self.ALL, "dinner": {self.FRIDAY, self.RE}, "DINNER friday": {self.FRIDAY, self.RE}, "dinn": {self.FRIDAY, self.RE}, "inner": set(),
            '"dinner on friday"': {self.FRIDAY, self.RE}, '"friday dinner"': {self.RE}, '"dinner on fri"': set(), "harbour": {self.FRIDAY, self.NOTE, self.CLOCK}, "harbour lamp": {self.NOTE},
            "cafe": {self.CAFE}, "zurich": {self.CAFE}, "ZÜRICH": {self.CAFE}, "jose": {self.CAFE}, "夏": {self.SUMMER}, "写真": {self.SUMMER}, "海の写真": {self.SUMMER}, "写海": set(),
            "from:ann": {self.FRIDAY, self.SUMMER, self.NOTE, self.CLOCK}, "from:bob@example.org": {self.RE}, "from:example.org": {self.RE}, "to:bob dinner": {self.FRIDAY}, 'from:"Lamp Shop"': {self.INVOICE},
            "to:office@harbour.example": {self.CLOCK}, "cc:harbour": {self.CLOCK}, "subject:lamp": set(), "lamp": {self.INVOICE, self.NOTE}, "lamp -broken": {self.INVOICE}, "-dinner -lamp": {self.CAFE, self.SUMMER, self.CLOCK},
            "warranty": {self.INVOICE}, "filename:terms": {self.INVOICE}, "filename:karte.png": {self.CAFE}, "has:attachment": {self.INVOICE, self.CAFE}, "has:picture": {self.CAFE}, "has:document": {self.INVOICE}, "-has:attachment lamp": {self.NOTE},
            "dinner OR warranty": {self.FRIDAY, self.RE, self.INVOICE}, "dinner or warranty": set(), "dinner OR lamp harbour": {self.FRIDAY, self.NOTE},
            "after:2016": {self.CAFE, self.SUMMER, self.CLOCK}, "before:2015": {self.FRIDAY, self.RE}, "before:2014-03-08": {self.FRIDAY}, "on:2014-03-08": {self.RE}, "after:2014-03-08 before:2015-06-02": {self.RE, self.INVOICE}, "year:2017": {self.SUMMER, self.CLOCK},
            "on:2014-03": {self.FRIDAY, self.RE}, "label:receipts": {self.INVOICE}, "label:travel-plans": {self.CAFE}, 'in:"Travel plans"': {self.CAFE}, "-label:inbox": {self.RE, self.NOTE}, "label:none-such": set(),
            "-after:2015": {self.FRIDAY, self.RE, self.NOTE}, "-year:2014 harbour": {self.NOTE, self.CLOCK}, "re:turn": {self.FRIDAY}, "o'clock": {self.CLOCK}, "50%": {self.NOTE}, "path_x": {self.NOTE}, "AND": {self.CLOCK}, "2015-77": {self.INVOICE},
        }.items():
            with self.subTest(text):
                self.assertEqual(self.find(text), says)

    def test_strange_input_is_no_fault(self):
        r = random.Random(1)
        texts = ['"', '""', "-", "--", "OR", "OR OR", "a OR", "OR a", "-OR", "from:", "from:-", 'from:"', "has:", "before:", "before:99", "before:2014-13", "after:0000", "on:9999-12-31", "year:9999", "*", "a*", "(", ")", "a AND (b", "NOT", "NEAR(a b)", "^a", "{a}", "a:b:c", "\0", "\\", "';DROP TABLE mail;--",
                 "ü" * 2000, "a " * 5000, "%", "_", "x" * 100_000, "\ud800", "inside:", "subject:subject:subject:", "-from:ann -to:bob", "📮"]
        texts += ["".join(r.choices('ab"-:( )*^{}+OR\'\\%_é\n', k=r.randint(1, 30))) for _ in range(3000)]
        for text in texts:
            asked = search.Asked(text)
            search.mails(self.db, asked, None, None, 0, None, True)
            search.years(self.db, asked)
        for text in texts[:60]:
            search.files(self.db, text, count=True)

    def test_found_only_inside_an_attachment(self):
        def inside(text):
            return [r["inside"] for r in search.mails(self.db, search.Asked(text))[0]]
        self.assertEqual((inside("warranty"), inside("lamp warranty"), inside("lamp")), ([True], [True], [False, False]))

    def test_within_a_folder_and_a_year(self):
        labels = {n: i for i, n in self.db.execute("SELECT id, name FROM label")}
        self.assertEqual(self.find("", labels["Inbox"]), {self.FRIDAY, self.INVOICE, self.CAFE, self.SUMMER, self.CLOCK})
        self.assertEqual(self.find("harbour", labels["Inbox"]), {self.FRIDAY, self.CLOCK})
        self.assertEqual(self.find("harbour", labels["Inbox"], "2017"), {self.CLOCK})
        self.assertEqual(self.find("", labels[""], "2014"), {self.FRIDAY, self.RE})
        self.assertEqual(self.find("", 999), set())
        self.assertNotIn("Opened", labels)

    def test_an_email_without_a_date_is_in_no_year(self):
        self.assertEqual(self.find("", None, "none"), {self.NOTE})
        self.assertEqual(search.years(self.db, search.Asked("harbour")), [("2017", 1), ("2014", 1), ("none", 1)])

    def test_a_year_is_the_readers_year(self):
        """An email of 31 December, 23:30 UTC is one of the next year in Berlin (-60), but not in New York (300)."""
        self.assertEqual((self.find("zurich", None, "2017", -60), self.find("zurich", None, "2016", -60)), ({self.CAFE}, set()))
        self.assertEqual((self.find("zurich", None, "2016", 300), self.find("on:2016-12-31 zurich", minutes=300)), ({self.CAFE}, {self.CAFE}))
        self.assertEqual(search.years(self.db, search.Asked("zurich"), None, -60), [("2017", 1)])

    def test_files(self):
        self.assertEqual([(f["name"], f["kind"], f["mails"], f["sender"]) for f in search.files(self.db)[0]], [("karte.png", "picture", 1, "José"), ("terms.docx", "document", 1, "Lamp Shop")])
        self.assertEqual([f["name"] for f in search.files(self.db, "TERM")[0]], ["terms.docx"])
        self.assertEqual([f["name"] for f in search.files(self.db, kind="picture")[0]], ["karte.png"])
        self.assertEqual(search.files(self.db, "%", count=True), ([], 0))


class Pages(Test):
    def test_every_email_comes_once_whatever_the_page(self):
        p, r = self.place(), random.Random(2)
        days = [f"{n} Mar 2014 10:00:00 +0000" for n in range(1, 8)]
        p.put("ann/a.mbox", google(*(("Inbox" if n % 2 else "Work", mail(f"N{n}", "tree lamp\n", date=r.choice(days))) for n in range(230))))
        p.take_in()
        with contextlib.closing(p.db()) as db:
            label = db.execute("SELECT id FROM label WHERE name='Work'").fetchone()[0]
            for asked, label, many in ((search.Asked(""), None, 230), (search.Asked("lamp"), None, 230), (search.Asked(""), label, 115), (search.Asked("lamp"), label, 115)):
                got, after = [], None
                while True:
                    rows, total = search.mails(db, asked, label, None, 0, after, True)
                    self.assertLessEqual(len(rows), search.PAGE)
                    got += [(x["date"], x["id"]) for x in rows]
                    if len(rows) < search.PAGE:
                        break
                    after = got[-1]
                self.assertEqual((len(got), len(set(got))), (many, many))
                self.assertEqual(got, sorted(got, reverse=True))


class Labels(Test):
    def test_names(self):
        self.assertEqual(store.shown_labels(["INBOX", "Opened", "Category Updates", "[Gmail]/Starred", "Work", "Sent Messages", "Sent", "important", "Deleted Messages"]), ["Inbox", "Starred", "Work", "Sent", "Trash"])


if __name__ == "__main__":
    unittest.main()
