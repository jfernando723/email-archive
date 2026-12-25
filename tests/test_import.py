"""Whole imports: nothing lost, nothing twice, numbers that add up, whatever happens in between."""

import contextlib
import csv
import errno
import io
import json
import os
import random
import re
import signal
import subprocess
import time
import unittest

import samples
from support import BOX, Place, Test, dies_after, google, mail, mbox, with_file, within, zipped
from test_message import ODD

from archive import jobs, message, store

STAMP = "takeout-202612%02dT080000Z-001.zip"


def letters(n: int, start: int = 0, size: int = 1) -> list[bytes]:
    r = random.Random(start)
    return [mail(f"Letter {k}", f"Number {k}: " + " ".join(r.choices("tree road lamp moon river stone cloud apple".split(), k=8 * size)) + "\n",
                 date=time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime(1_300_000_000 + k * 40_000))) for k in range(start, start + n)]


class Family(Test):
    """The made-up family's exports (samples.py), as a whole."""

    @classmethod
    def setUpClass(cls):
        cls.p = Place()
        years = range(2017, 2027)
        samples.main(cls.p.root, years)
        cls.summaries = {f"{s['account']} {s['export']}": s for s in cls.p.take_in()}
        cls.boxes = {name: samples.life(who, n + 1, years).mails for n, (name, who) in enumerate((("alex", samples.ALEX), ("sam", samples.SAM), ("family", samples.FAMILY)))}

    @classmethod
    def tearDownClass(cls):
        cls.p.close()

    def test_numbers(self):
        for s in self.summaries.values():
            self.adds_up(s)
            self.assertEqual((s["unreadable"], s["again"], s["notes"]), (0, 0, []))
        spam = {who: sum(m[0] == ["Spam"] for m in box) for who, box in self.boxes.items()}
        first, second = (self.summaries[f"alex@example.com takeout-202612{x}"] for x in ("01T080000Z", "20T080000Z-001.zip"))
        self.assertEqual(first["new"] + second["new"], len(self.boxes["alex"]) - spam["alex"])
        self.assertEqual(second["read"], len(self.boxes["alex"]) - len(self.boxes["alex"]) // 3)
        self.assertEqual(self.summaries["sam@example.com takeout-20261202T090000Z-001.zip"]["new"], len(self.boxes["sam"]) - spam["sam"])
        unlabelled = sum(m[0] == ["Spam"] for m in self.boxes["family"][:70])       # a plain mailbox file does not say what was spam
        self.assertEqual(sum(s["new"] for k, s in self.summaries.items() if k.startswith("family")), len(self.boxes["family"]) - spam["family"] + unlabelled)
        self.assertEqual(self.p.ask("SELECT count(*) FROM mail")[0], len(self.p.files()))

    def test_every_email_is_there_as_it_was(self):
        held = {k: v for k, v in self.p.files().items()}
        for who, folder in (("alex", "alex@example.com"), ("sam", "sam@example.com"), ("family", "family@icloud.example")):
            wanted = sorted(raw.rstrip(b"\n") for n, (labels, _, raw) in enumerate(self.boxes[who]) if labels != ["Spam"] or who == "family" and n < 70)
            self.assertEqual(sorted(v.rstrip(b"\n") for k, v in held.items() if k.startswith(folder + "/")), wanted, who)

    def test_labels_are_combined(self):
        labels = {(a, l): n for a, l, n in self.p.everything()["labels"]}
        self.assertEqual(labels["alex@example.com", ""], len(self.boxes["alex"]) - sum(m[0] == ["Spam"] for m in self.boxes["alex"]))
        self.assertGreater(labels["alex@example.com", "Tax 2026"], 3)
        self.assertEqual(labels["sam@example.com", "Travel"], sum("Travel" in m[0] for m in self.boxes["sam"]))
        self.assertFalse({"Opened", "Archived", "Unread", "Important", "Category Updates", "Spam"} & {l for _, l in labels})

    def test_nothing_is_left_to_read(self):
        self.assertEqual(self.p.waiting(), [])

    def test_lists_name_every_email(self):
        for full in self.p.files(".csv"):
            with open(os.path.join(self.p.mail, full), encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            with open(os.path.join(self.p.mail, full[:-4] + ".json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["read"], len(rows))
            for r in rows:
                self.assertEqual(bool(r["file"]), r["result"] in ("new", "already held", "twice in this export"))
                if r["file"]:
                    self.assertTrue(os.path.exists(os.path.join(self.p.mail, r["file"])))
                    self.assertIn(r["fingerprint"][:12], r["file"])
        self.assertIn("Grandma June <june.marlow@example.net>", "".join(v.decode() for v in self.p.files(".csv").values()))

    def test_the_index_is_the_same_when_made_again(self):
        other = Place()
        self.addCleanup(other.close)
        other.mail, other.index = self.p.mail, other.index
        other.job("rebuild")
        self.assertEqual(other.everything(), self.p.everything())
        self.assertEqual(len(other.ask("SELECT * FROM import")), 5)
        self.assertEqual([e.name for e in other.waiting()], [])
        words = "SELECT rowid FROM words WHERE words MATCH ?"
        for q in ("warranty", "sender : june", "inside : owl", '"harbour" *'):
            path = "SELECT path FROM mail WHERE id IN (%s) ORDER BY 1" % words
            self.assertEqual(other.ask(path, q), self.p.ask(path, q))
            self.assertTrue(self.p.ask(path, q), q)

    def test_a_check_finds_nothing_wrong(self):
        before = self.p.files("")
        self.p.job("check")
        self.assertEqual(self.p.everything()["faults"], [])
        self.assertEqual(self.p.files(""), before)


class Duplicates(Test):
    def test_the_same_mail_from_four_places(self):
        p, some = self.place(), letters(20) + [with_file("Plan", "plan.pdf", "application/pdf", b"%PDF" + bytes(range(256)) * 20, "From here:\n>From there\n")]
        p.put("ann/" + STAMP % 1, zipped({BOX: google(*(("Inbox,Unread", m) for m in some))}))
        p.put("ann/" + STAMP % 9, zipped({BOX: google(*(("Inbox,Opened,Kept", m) for m in some))}))
        p.put("ann/Inbox.mbox/mbox", mbox(*(b"Status: RO\n" + m for m in some)))
        p.put("ann/loose/a.eml", some[0].replace(b"\n", b"\r\n"))
        p.put("ann/loose/b.eml", some[-1])
        done = {s["export"]: s for s in p.take_in()}
        self.assertEqual(sum(s["new"] for s in done.values()), 21)
        self.assertEqual(sum(s["held"] for s in done.values()), 44)
        self.assertEqual(sorted(map(message.identity, p.files().values())), sorted(message.identity(message.as_kept(m)) for m in some))
        self.assertEqual(p.ask("SELECT count(*), max(mails) FROM file"), [(1, 1)])

    def test_twice_in_one_export(self):
        p, some = self.place(), letters(3)
        p.put("ann/a.zip", zipped({"Takeout/Mail/Inbox.mbox": google(*(("Inbox", m) for m in some)), "Takeout/Mail/Work.mbox": google(("Work", some[1]))}))
        (s,) = p.take_in()
        self.assertEqual((s["read"], s["new"], s["again"]), (4, 3, 1))
        self.assertEqual(p.ask("SELECT l.name FROM labelled x JOIN mail m ON m.id=x.mail JOIN label l ON l.id=x.label WHERE m.subject='Letter 1' ORDER BY 1"), ["", "Inbox", "Work"])

    def test_the_same_email_in_two_accounts_is_one_file_with_both(self):
        p, m = self.place(), letters(1)[0]
        p.put("ann/a.mbox", mbox(m))
        p.put("bob/b.mbox", mbox(m))
        p.take_in()
        self.assertEqual(len(p.files()), 1)
        self.assertEqual(p.ask("SELECT a.name, l.mails FROM label l JOIN account a ON a.id=l.account WHERE l.name=''"), [("ann", 1), ("bob", 1)])

    def test_a_file_sent_twice_is_listed_once_and_both_emails_stay_whole(self):
        p, data = self.place(), bytes(range(256)) * 300
        p.put("ann/a.mbox", mbox(with_file("First", "a.bin", "application/octet-stream", data), with_file("Second", "copy of a.bin", "application/octet-stream", data)))
        p.take_in()
        self.assertEqual(p.ask("SELECT name, mails FROM file"), [("a.bin", 2)])
        for kept in p.files().values():
            self.assertEqual(message.Mail(kept).files()[0].part.content(), data)

    def test_a_spam_label_that_came_later_loses_nothing(self):
        p, m = self.place(), letters(1)[0]
        p.put("ann/" + STAMP % 1, zipped({BOX: google(("Inbox", m))}))
        p.take_in()
        p.put("ann/" + STAMP % 2, zipped({BOX: google(("Spam", m))}))
        self.assertEqual(p.take_in()[0]["spam"], 1)
        self.assertEqual(len(p.files()), 1)

    def test_trash(self):
        p, (a, b) = self.place(), letters(2)
        p.put("ann/" + STAMP % 1, zipped({BOX: google(("Inbox", a), ("Trash", b))}))
        p.take_in()
        p.put("ann/" + STAMP % 2, zipped({BOX: google(("Trash", a), ("Trash", b))}))
        p.take_in()
        self.assertEqual(p.ask("SELECT l.name, m.subject FROM labelled x JOIN mail m ON m.id=x.mail JOIN label l ON l.id=x.label WHERE l.name<>'' ORDER BY 2"), [("Inbox", "Letter 0"), ("Trash", "Letter 1")])


class Odd(Test):
    """One odd email must not keep the others out, and none is left out without a word."""

    def test_every_odd_one_is_kept_and_so_are_the_others(self):
        p, good = self.place(), letters(10)
        p.put("ann/" + STAMP % 5, zipped({BOX: google(*good[:5], *(raw for what, raw in ODD.items() if "million" not in what), *good[5:])}))
        (s,) = p.take_in()
        self.adds_up(s)
        self.assertEqual((s["new"], s["unreadable"], s["notes"]), (10 + len(ODD) - 1, 0, []))
        before = p.everything()
        store.forget_index(p.index)
        p.job("rebuild")
        self.assertEqual(p.everything(), before)

    def test_one_that_cannot_be_taken_apart(self):
        p = self.place()
        p.put("ann/a.mbox", mbox(*letters(3)))
        real = message.Mail.text
        message.Mail.text = lambda self, most=0: 1 / 0 if self.subject == "Letter 1" else real(self, most)
        try:
            (s,) = p.take_in()
        finally:
            message.Mail.text = real
        self.assertEqual((s["new"], s["plain"], len(p.files())), (3, 1, 3))
        self.assertEqual(p.ask("SELECT count(*) FROM words WHERE words MATCH 'number'"), [3])

    def test_one_that_never_ends(self):
        """Nobody knows one. If there is, it is stopped, kept whole, and the others are not kept waiting."""
        p = self.place()
        p.put("ann/a.mbox", mbox(*letters(3)))
        real, most = message.Mail.text, store.MOST_SECONDS

        def text(mail, most=0):
            while mail.subject == "Letter 1":
                pass
            return real(mail, most)
        message.Mail.text, store.MOST_SECONDS = text, 0.3
        try:
            (s,) = p.take_in()
        finally:
            message.Mail.text, store.MOST_SECONDS = real, most
        self.assertEqual((s["new"], s["plain"], len(p.files())), (3, 1, 3))
        self.assertEqual(p.ask("SELECT count(*) FROM words WHERE words MATCH 'number'"), [3])

    def test_what_is_no_proper_email_is_kept_as_it_is(self):
        p = self.place()
        p.put("ann/a.zip", zipped({"1.eml": b"\xef\xbb\xbf" + mail("With a mark"), "2.eml": b"\r\n" + mail("Empty line first"), "3.eml": b"only text, key 3\n", "4.eml": b"\n \n", "5.eml": bytes(range(256)) * 9}))
        p.put("ann/b.mbox", google(b"this line was broken by a server\n" + mail("key 4"), b"just a note to myself, key 5\n"))
        a, b = p.take_in()
        self.assertEqual((a["new"], a["unreadable"], b["new"], b["unreadable"]), (4, 1, 2, 0))
        kept = b"".join(p.files().values())
        for key in (b"With a mark", b"Empty line first", b"key 3", b"key 4", b"key 5", bytes(range(256)) * 9):
            self.assertIn(key, kept)
        self.assertEqual(sorted(p.ask("SELECT subject FROM mail WHERE subject<>''")), ["Empty line first", "With a mark"])


class Names(Test):
    def test_folders_and_files_are_safe_on_any_system(self):
        p = self.place()
        for n, account in enumerate(("ann", "Ann's Mail 📮", "a:b*c?", "dots...", "Ünï", "x" * 200)):
            p.put(f"{account}/a.mbox", mbox(mail(f"../../etc/passwd {account}", date=None), mail("CON: a/b\\c:*?\"<>| " + "long " * 900 + account), mail("📮📮", message_id=f"<{n}@x>")))
        p.take_in()
        files = p.files()
        self.assertEqual(len(files), 18)
        for path in files:
            self.assertRegex(path, r"^[^/\\:*?\"<>|\x00-\x1f]+/(\d{4}/\d\d/\d{4}-\d\d-\d\d_\d{4}|no date/no-date)_[a-z0-9-]+_[0-9a-f]{12}\.eml$")
            self.assertLess(max(len(x.encode()) for x in path.split("/")), 255)
            self.assertFalse(any(x.startswith(".") or x.endswith((".", " ")) for x in path.split("/")))

    def test_long_names_in_other_letters(self):
        """A disk takes 255 bytes for a name, and one letter may need four of them."""
        p = self.place()
        for account in ("தமிழ் மின்னஞ்சல் " * 4, "සිංහල" * 13, "📮" * 60):
            p.put(f"{account}/{'நாள் ' * 15}.mbox", mbox(mail(account * 3)))
        self.assertEqual([s["new"] for s in p.take_in()], [1, 1, 1])
        before = p.everything()
        for path in (*p.files(), *p.files(".csv"), *p.files(".json")):
            self.assertLess(max(len(x.encode()) for x in path.split("/")), 200)
        store.forget_index(p.index)
        p.job("rebuild")
        self.assertEqual(p.everything(), before)

    def test_the_report_says_which_came_without_their_attachments(self):
        p, whole = self.place(), with_file("Plan", "a.pdf", "application/pdf", b"%PDF-1.4")
        bare = whole[:whole.index(b"base64") + 6] + b"\nX-Apple-Content-Length: 12\n\n--b1--\n"
        p.put("ann/a.mbox", mbox(bare, mail("Two"), bare.replace(b"Plan", b"Plan B")))
        p.put("bob/a.mbox", mbox(whole))
        a, b = p.take_in()
        self.assertEqual((a["new"], a["notes"], b["notes"]), (3, ["2 emails came without attachments, because Mail had not fetched them to that Mac yet"], []))

    def test_the_report_says_when_an_export_was_not_packed(self):
        p = self.place()
        p.put("ann/a.mbox", mbox(*letters(3)))
        p.put("ann/b.zip", zipped({"a.mbox": mbox(*letters(3))}))
        a, b = p.take_in()
        self.assertEqual((a["loose"], "loose" in b, a["notes"], b["notes"]), (True, False, [], []))

    def test_folder_names_stay_the_same_when_the_index_is_made_again(self):
        p, names = self.place(), ["'quoted'", "=1+1", "'=1", "two  spaces", "ends in a space ", "L" * 230, 'with "marks", and more', "-", "Ünï"]
        p.put("ann/m.zip", zipped({f"Mail/{f}/{n}.eml": mail(f"No {n}") for n, f in enumerate(names)}))
        p.take_in()
        before = p.everything()
        self.assertEqual(len({l for l in before["labels"] if l[1]}), len(names))
        store.forget_index(p.index)
        p.job("rebuild")
        self.assertEqual(p.everything(), before)

    def test_subjects_do_not_become_formulas_in_the_list(self):
        p = self.place()
        p.put("ann/a.mbox", mbox(mail('=HYPERLINK("http://x")'), mail("+1"), mail("-1"), mail("@x")))
        p.take_in()
        (made,) = p.files(".csv").values()
        for row in csv.DictReader(io.StringIO(made.decode("utf-8-sig"))):
            self.assertTrue(row["subject"].startswith("'"))
            self.assertEqual(row["from"], "Ann Example <ann@example.com>")

    def test_the_read_me(self):
        p = self.place()
        p.put("ann/a.mbox", mbox(*letters(1)))
        p.take_in()
        (text,) = p.files("READ ME FIRST.txt").values()
        self.assertIn(b"Any mail program opens it", text)

    def test_the_exports_folder_is_only_read(self):
        p = self.place()
        samples.main(p.root, range(2010, 2011))

        def look():
            return sorted((f, n, os.stat(os.path.join(f, n)).st_size, os.stat(os.path.join(f, n)).st_mtime_ns) for f, _, names in os.walk(p.exports) for n in names)
        before = look()
        for folder, _, _ in os.walk(p.exports):
            os.chmod(folder, 0o555)
        p.take_in()
        self.assertEqual(look(), before)


class Interrupted(Test):
    """Stopped at any moment, an import leaves nothing half done that the next one does not put right."""

    FEW = "jobs.BATCH_MAILS=40"

    def test_killed_again_and_again(self):
        r, some = random.Random(8), letters(900)
        calm, wild = self.place(), self.place()
        for p in (calm, wild):
            p.put("ann/" + STAMP % 1, zipped({BOX: google(*(("Inbox" + (",Work" if n % 3 else ""), m) for n, m in enumerate(some)))}))
        calm.take_in()
        wild.job("rebuild")
        (e,) = wild.waiting()
        for batches, half in ((0, True), (1, False), (2, True), (6, True), (8, False)):
            job = wild.start("import", e.mark, first=dies_after(batches, half))
            job.communicate()
            self.assertEqual(job.returncode, -signal.SIGKILL)
        for n in range(6):                                           # and wherever it happens to be
            job = wild.start("import", e.mark, first=self.FEW)
            job.stdout.readline()
            time.sleep(r.random() * 0.15)
            job.send_signal(signal.SIGKILL if n % 3 else signal.SIGTERM)
            job.communicate()
        self.assertTrue(wild.waiting(), "it was never interrupted")
        self.assertGreater(len(wild.files()), 40)
        (s,) = wild.take_in()
        self.assertEqual((s["read"], s["new"], s["held"], s["again"]), (900, 900, 0, 0))
        self.assertEqual(wild.everything(), calm.everything())
        self.assertEqual(wild.files(), calm.files())
        wild.job("check")
        self.assertEqual(wild.files(".part"), {})
        self.assertEqual(wild.everything()["faults"], [])
        self.assertEqual(len(wild.files(".csv")), 1)

    def test_told_to_stop_it_takes_back_what_is_half_done(self):
        p = self.place()
        p.put("ann/a.zip", zipped({BOX: google(*letters(3000))}))
        p.job("rebuild")
        job = p.start("import", p.waiting()[0].mark, first=self.FEW + "\njobs.Batch.add = lambda *a: jobs.time.sleep(0.01)")
        while json.loads(job.stdout.readline()).get("read", 0) < 5:
            pass
        job.terminate()
        _, err = job.communicate(timeout=20)
        self.assertEqual(job.returncode, 143, err)
        self.assertIn("goes on another time", err)
        self.assertEqual(p.files(".part"), {})

    def broken(self, name: str, fails, n: int, p: Place) -> None:
        """Lets the n-th call of a function in store.py fail during an import."""
        holder, _, attribute = name.rpartition(".")
        there = getattr(store, holder) if holder else store
        real, count = getattr(there, attribute), [0]

        def instead(*a, **k):
            count[0] += 1
            return fails(*a) if count[0] == n else real(*a, **k)
        setattr(there, attribute, instead)
        try:
            self.assertNotEqual(p.job("import", p.waiting()[0].mark, ok=False), 0)
        finally:
            setattr(there, attribute, real)
        self.assertGreaterEqual(count[0], n)

    def test_a_full_disk(self):
        for n in (1, 7, 25):
            p = self.place()
            p.put("ann/a.mbox", mbox(*letters(30)))
            p.job("rebuild")

            def full(*_):
                raise OSError(errno.ENOSPC, "No space left on device")
            self.broken("os.replace", full, n, p)
            self.assertIn({"fault": "The disk is full."}, p.told)
            self.assertEqual(p.files(".part"), {})
            self.assertEqual(p.ask("SELECT count(*) FROM mail"), [0])
            (s,) = p.take_in()
            self.assertEqual((s["new"], s["held"], len(p.files())), (30, 0, 30))

    def test_a_disk_that_gives_back_something_else(self):
        p = self.place()
        p.put("ann/a.mbox", mbox(*letters(30)))
        p.job("rebuild")
        self.broken("hash_on_disk", lambda *_: b"something else", 12, p)
        self.assertIn("the disk gave back something else", p.told[-1]["fault"])
        self.assertEqual(p.ask("SELECT count(*) FROM mail"), [0])
        self.assertEqual(p.take_in()[0]["new"], 30)

    @unittest.skipUnless(os.getuid(), "root may write anywhere")
    def test_a_folder_that_may_not_be_written(self):
        p = self.place()
        p.put("ann/a.mbox", mbox(*letters(3)))
        p.job("rebuild")
        os.chmod(p.mail, 0o555)
        self.assertNotEqual(p.job("import", p.waiting()[0].mark, ok=False), 0)
        self.assertIn("EmailArchive/mail", p.told[-1]["fault"])
        self.assertIn("may not be written", p.told[-1]["fault"])
        os.chmod(p.mail, 0o755)
        self.assertEqual(p.take_in()[0]["new"], 3)

    def test_two_jobs_at_once(self):
        p = self.place()
        p.put("ann/a.zip", zipped({BOX: google(*letters(200))}))
        p.job("rebuild")
        job = p.start("import", p.waiting()[0].mark, first="jobs.Batch.add = lambda *a: jobs.time.sleep(0.005)")
        job.stdout.readline()
        self.assertEqual(p.job("check", ok=False), 3)
        job.communicate()
        self.assertEqual(p.last()["new"], 200)

    def test_a_rebuild_that_was_stopped_goes_on(self):
        p = self.place()
        p.put("ann/a.zip", zipped({BOX: google(*(("Work" if n % 5 else "Trash", m) for n, m in enumerate(letters(1500))))}))
        p.take_in()
        p.put("ann/b.zip", zipped({BOX: google(*(("Trash" if n % 5 else "Work", m) for n, m in enumerate(letters(50))))}))
        p.take_in()
        before = p.everything()
        store.forget_index(p.index)
        for batches in (3, 11, 5, 19):                               # the last: just before it is all done
            p.start("rebuild", first=dies_after(batches)).communicate()
            self.assertEqual(store.state(p.index), "unfinished")
        p.job("rebuild")
        self.assertEqual(p.everything(), before)


class Repair(Test):
    def setUp(self):
        self.p, self.some = self.place(), letters(12)
        self.p.put("ann/a.mbox", mbox(*self.some))
        self.p.take_in()
        self.before = self.p.files()
        self.paths = sorted(self.before)

    def full(self, n: int) -> str:
        return os.path.join(self.p.mail, self.paths[n])

    def test_gone_and_altered_files_are_found_and_put_back(self):
        os.unlink(self.full(2))
        with open(self.full(5), "r+b") as f:
            f.write(b"X")
        with open(self.full(7), "ab") as f:
            f.write(b"\n")
        self.p.job("check")
        found = dict(self.p.ask("SELECT m.path, f.what FROM fault f JOIN mail m ON m.id=f.mail"))
        self.assertEqual(found, {self.paths[2]: "gone", self.paths[5]: "damaged", self.paths[7]: "damaged"})
        os.utime(os.path.join(self.p.exports, "ann/a.mbox"), (9, 9))
        (s,) = self.p.take_in()
        self.assertEqual((s["new"], s["held"]), (0, 12))
        self.assertEqual(self.p.files(), self.before)
        self.p.job("check")
        self.assertEqual(self.p.everything()["faults"], [])

    def test_a_damaged_file_is_named_when_the_index_is_made_again(self):
        with open(self.full(5), "r+b") as f:
            f.write(b"X")
        store.forget_index(self.p.index)
        self.p.job("rebuild")
        self.assertEqual(self.p.ask("SELECT count(*) FROM mail"), [11])
        self.assertEqual(json.loads(self.p.ask("SELECT value FROM meta WHERE name='damaged'")[0]), [self.paths[5]])

    def test_emails_lost_in_a_move_are_named(self):
        """Not all files arrive on the new machine. The lists know what there was."""
        for n in (1, 4, 6):
            os.unlink(self.full(n))
        store.forget_index(self.p.index)
        self.p.job("rebuild")
        self.assertEqual(sorted(self.p.ask("SELECT path FROM lost")), [self.paths[n] for n in (1, 4, 6)])
        with contextlib.closing(self.p.db()) as db:
            self.assertTrue(store.anything_wrong(db))
        with open(self.full(1), "wb") as f:                          # one is put back by hand, the others come out of the export again
            f.write(self.before[self.paths[1]])
        self.p.job("check")
        self.assertEqual(sorted(self.p.ask("SELECT path FROM lost")), [self.paths[n] for n in (4, 6)])
        os.utime(os.path.join(self.p.exports, "ann/a.mbox"), (9, 9))
        self.assertEqual(self.p.take_in()[0]["new"], 2)
        with contextlib.closing(self.p.db()) as db:
            self.assertFalse(store.anything_wrong(db))
        self.assertEqual(self.p.files(), self.before)

    @unittest.skipUnless(os.getuid(), "root may read everything")
    def test_what_may_not_be_read_is_named_and_the_rest_is_shown(self):
        self.p.put("bob/b.mbox", mbox(*letters(3, 50)))
        self.p.take_in()
        bobs = os.path.join(self.p.mail, sorted(x for x in self.p.files() if x.startswith("bob"))[0])
        os.chmod(self.full(3), 0)
        os.chmod(os.path.dirname(bobs), 0)
        store.forget_index(self.p.index)
        self.p.job("rebuild")
        self.assertEqual(self.p.ask("SELECT count(*) FROM mail"), [11])
        self.assertEqual(sorted(json.loads(self.p.ask("SELECT value FROM meta WHERE name='damaged'")[0])), [self.paths[3], os.path.dirname(os.path.relpath(bobs, self.p.mail))])
        self.assertEqual(self.p.ask("SELECT count(*) FROM lost"), [3])

    def test_a_list_that_somebody_altered(self):
        (list_,) = self.p.files(".csv")
        full = os.path.join(self.p.mail, list_)
        with open(full, "rb") as f:
            whole = f.read()
        for how, labelled, named in ((whole.replace(b"Letter 2", b'Let"ter\r 2', 1), 12, []), (whole.replace(b",", b";"), 12, [list_]), (b"", 12, [list_])):
            with open(full, "wb") as f:
                f.write(how)
            store.forget_index(self.p.index)
            self.p.job("rebuild")
            self.assertEqual(self.p.ask("SELECT count(DISTINCT mail) FROM labelled"), [labelled])
            self.assertEqual(json.loads(self.p.ask("SELECT value FROM meta WHERE name='damaged'")[0]), named)

    def test_a_report_that_somebody_altered(self):
        """It is left out. Nothing that reads it must stumble over it."""
        (name,) = self.p.files(".json")
        full = os.path.join(self.p.mail, name)
        with open(full, encoding="utf-8") as f:
            whole = json.load(f)
        for what, shown in ((whole, 1), (whole | {"added later": 1}, 1), ([], 0), ({"finished": 1}, 0), (whole | {"read": "12"}, 0), (whole | {"files": None}, 0), (whole | {"mark": 5}, 0)):
            with open(full, "w", encoding="utf-8") as f:
                json.dump(what, f)
            store.forget_index(self.p.index)
            self.p.job("rebuild")
            self.assertEqual((self.p.ask("SELECT count(*) FROM import"), self.p.ask("SELECT count(DISTINCT mail) FROM labelled")), ([shown], [12]), what)

    def test_a_moved_file_is_not_gone(self):
        os.makedirs(os.path.join(self.p.mail, "ann/elsewhere"))
        os.rename(self.full(3), os.path.join(self.p.mail, "ann/elsewhere/renamed.eml"))
        self.p.job("check")
        self.assertEqual(self.p.everything()["faults"], [])
        self.assertEqual(self.p.ask("SELECT count(*) FROM mail WHERE path='ann/elsewhere/renamed.eml'"), [1])

    def test_an_eml_put_in_by_hand_is_found_by_the_check(self):
        with open(os.path.join(self.p.mail, "ann/by hand.eml"), "wb") as f:
            f.write(mail("By hand"))
        self.p.job("check")
        self.assertEqual(self.p.ask("SELECT path FROM mail WHERE subject='By hand'"), ["ann/by hand.eml"])

    def test_half_written_files_are_tidied_away(self):
        left = os.path.join(self.p.mail, "ann/.x_1234.eml.part")
        with open(left, "wb") as f:
            f.write(b"half")
        self.p.job("check")
        self.assertFalse(os.path.exists(left))
        self.assertEqual(self.p.files(), self.before)

    def test_a_damaged_index_is_noticed(self):
        self.p.job("rebuild")
        with open(store.index_file(self.p.index), "r+b") as f:
            f.seek(4096 * 6)
            f.write(b"\xff" * 4096 * 12)
        self.assertEqual(self.p.job("check", ok=False), jobs.BROKEN)

    def test_a_damaged_export_takes_nothing_in_and_is_told(self):
        data = bytearray(zipped({BOX: google(*letters(50, 100))}))
        data[len(data) // 2] ^= 255
        self.p.put("ann/" + STAMP % 5, bytes(data))
        (s,) = self.p.take_in()
        self.assertIn("damaged", s["fault"])
        self.assertEqual((s["read"], len(self.p.files())), (0, 12))
        self.p.put("ann/" + STAMP % 5, zipped({BOX: google(*letters(50, 100))}))
        self.assertEqual(self.p.take_in()[0]["new"], 50)


def made_to_fill_the_memory() -> dict[str, bytes]:
    """Emails nobody sends but somebody who means harm."""
    def part(head: bytes, body: bytes) -> bytes:
        return mail("Odd", b"--b\n" + head + b"\n\n" + body + b"\n--b--\n", content_type="multipart/mixed; boundary=b")
    nested = mail("Inner", b"y" * 75 + (b"\n" + b"y" * 75) * 260_000)
    for _ in range(40):
        nested = b"Content-Type: message/rfc822\nContent-Transfer-Encoding: quoted-printable\nSubject: Odd\n\n" + nested
    return {"flowed lines": mail("Odd", "a \n" * 1_500_000, content_type="text/plain; format=flowed"), "a type": mail("Odd", content_type="text/plain" + ";" * 1_000_000),
            "emails in emails": b"From: a@example.com\n" + nested, "a page with one odd letter": mail("Odd", "\U0001F600" + "word " * 8_000_000, content_type="text/html; charset=utf-8"),
            "header lines": b"Subject: Odd\n" + b"a:b\n" * 3_000_000 + b"\nx\n", "coded words": mail("Odd " + "=?utf-8?q?a?= " * 400_000),
            "base64 that ends again and again": part(b"Content-Type: application/x; name=x.txt\nContent-Transfer-Encoding: base64", b"A=" * 1_500_000),
            "uuencoded": part(b"Content-Type: application/x; name=x.txt\nContent-Transfer-Encoding: x-uuencode", b"begin 644 x\n" + b"#0V%T\n" * 3_000_000 + b"end"),
            "an office file": with_file("Odd", "x.docx", "application/octet-stream", zipped({"word/document.xml": "<w:t>\U0001F600" + "a" * 59_000_000}))}


SAY_THE_PEAK = r"""
import atexit, re, resource
def peak():
    try:
        with open("/proc/self/status") as f:                         # Linux. Its other figure takes in the program that started this one
            return int(re.search(r"VmHWM:\s*(\d+)", f.read())[1]) * 1024
    except OSError:
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
atexit.register(lambda: sys.stderr.write(f"\nPEAK {peak()}"))
"""


class Size(Test):
    def test_memory_with_large_attachments(self):
        """Ten emails with 25 MB of attachments each, the most Google takes: far below the container's limit."""
        p, r = self.place(), random.Random(4)
        block = r.randbytes(1_000_000)
        with open(p.put("ann/a.mbox", b""), "wb") as f:
            for n in range(4):
                f.write(mbox(with_file(f"Large {n}", f"{n}.bin", "application/octet-stream", bytes([n]) + block * 25)))
        peak = self.peak(p)
        self.assertEqual(p.last()["new"], 4)
        self.assertLess(peak, 200, f"{peak:.0f} MB")

    def peak(self, p: Place) -> float:
        """Imports the one export there is, and says how many MB of memory that took at most."""
        p.job("rebuild")
        p.env["MallocLargeCache"] = "0"                              # or a Mac would keep what the program gave back, for later
        job = p.start("import", p.waiting()[0].mark, first=SAY_THE_PEAK)
        _, err = job.communicate()
        return int(re.search(r"PEAK (\d+)", err)[1]) / 1e6

    def test_emails_made_to_fill_the_memory(self):
        """Each of them once took between 500 and 2,000 MB, or hours."""
        odd = made_to_fill_the_memory()
        p, good = self.place(), letters(6)
        p.put("ann/a.mbox", mbox(*good[:3], *odd.values(), *good[3:]))
        with within(12):
            peak = self.peak(p)
        s = p.last()
        self.assertEqual((s["new"], s["unreadable"], s.get("plain")), (6 + len(odd), 0, None))
        self.assertLess(peak, 300, f"{peak:.0f} MB")


if __name__ == "__main__":
    unittest.main()
