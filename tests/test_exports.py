"""Finding exports, and reading the emails out of them."""

import contextlib
import gzip
import io
import os
import random
import struct
import tarfile
import unittest
import zipfile
import zlib

from support import BOX, Test, google, mail, mbox, tgz, with_file, zipped

from archive import exports, message

SOME = [mail("One"), with_file("Two", "a.txt", "text/plain", b"From x\n" * 50), mail("Three", "From here on\n>From there\n\nFrom a@b Mon Jan  1 00:00:00 2020\nnot an email\n"),
        mail("Four", "ü" * 300 + "\n"), mail("Five", ""), mail("Six", "\n\nempty lines first and last\n\n\n")]


def kept(found) -> list[bytes]:
    return [message.as_kept(f.raw, f.from_mailbox_file) for f in found]


def cut(box: bytes, *at: int) -> list[exports.Found]:
    m, out, before = exports._Mailbox("x.mbox", "x"), [], 0
    for a in (*sorted(at), len(box)):
        out += m.feed(box[before:a])
        before = a
    return out + [*m.end()]


class Finding(Test):
    def test_what_belongs_together(self):
        for names, says in (
            (["takeout-20261224T101500Z-001.zip", "takeout-20261224T101500Z-002.zip", "takeout-20261224T101500Z-010.zip"], [("takeout-20261224T101500Z", "3 4 5 6 7 8 9")]),
            (["takeout-20261224T101500Z-001.zip"], [("takeout-20261224T101500Z-001.zip", "")]),
            (["takeout-20261224T101500Z-002.zip"], [("takeout-20261224T101500Z-002.zip", "1")]),
            (["takeout-20261224T101500Z-001.zip", "takeout-20270101T000000Z-001.zip"], [("takeout-20261224T101500Z-001.zip", ""), ("takeout-20270101T000000Z-001.zip", "")]),
            (["takeout-20261224T101500Z-3-001.zip"], [("takeout-20261224T101500Z-3-001.zip", "")]),
            (["takeout-20261224T101500Z-001.tgz", "takeout-20261224T101500Z-002.tgz"], [("takeout-20261224T101500Z", "")]),
            (["iCloud Mail Part 1 of 3.zip", "iCloud Mail Part 3 of 3.zip"], [("iCloud Mail", "2")]),
            (["iCloud Mail Part 1 of 3.zip", "iCloud Mail Part 3 of 3 (1).zip", "iCloud Mail Part 3 of 3.zip"], [("iCloud Mail", "2")]),
            (["takeout-20261224T101500Z-001.zip", "takeout-20261224T101500Z-004.zip", "takeout-20261224T101500Z-004 (1).zip"], [("takeout-20261224T101500Z", "2 3")]),
            (["takeout-20261224T101500Z-001(1).zip", "takeout-20261224T101500Z-003.zip", "takeout-20261224T101500Z-003-2.zip"], [("takeout-20261224T101500Z", "2")]),
            (["takeout-20261224T101500Z-1-001.zip", "takeout-20261224T101500Z-1-003.zip", "takeout-20261224T101500Z-2-001.zip"], [("takeout-20261224T101500Z", "1-002")]),
            (["mail-2019.zip", "mail-2020.zip"], [("mail-2019.zip", ""), ("mail-2020.zip", "")]),
            (["Old.mbox", "New.mbox"], [("New.mbox", ""), ("Old.mbox", "")]),
            (["1.eml", "2.EML", "a-001.eml", "b.mbox"], [("Single emails", ""), ("b.mbox", "")]), (["a-002.eml"], [("a-002.eml", "")]),
            ([".DS_Store", "@eaDir", "~$x.zip", "._a.zip", ".b.zip.icloud"], []), ([".NET.zip"], [(".NET.zip", "")])):
            p = self.place()
            for name in names:
                p.put(f"ann/{name}", b"x")
            found, outside = exports.find(p.exports)
            self.assertEqual([(e.name, " ".join(e.missing)) for e in found], says, names)
            self.assertEqual(outside, [])

    def test_unpacked_folders_go_together(self):
        p = self.place()
        for path in ("ann/Takeout/Mail/All-001.mbox", "ann/Takeout 2/Mail/All-002.mbox", "ann/Takeout 2/Mail/@eaDir/All-002.mbox@SynoEAStream", "ann/Takeout/.DS_Store", "ann/Takeout/._x.eml",
                     "ann/Takeout/.NET/1.eml"):
            p.put(path, b"x")
        (e,), _ = exports.find(p.exports)
        self.assertEqual([f[0] for f in e.files], ["ann/Takeout/.NET/1.eml", "ann/Takeout/Mail/All-001.mbox", "ann/Takeout 2/Mail/All-002.mbox"])

    def test_files_in_no_accounts_folder_are_named(self):
        p = self.place()
        p.put("takeout-20261224T101500Z-001.zip", b"x")
        p.put(".DS_Store", b"x")
        self.assertEqual(exports.find(p.exports), ([], ["takeout-20261224T101500Z-001.zip"]))

    def test_links_are_not_followed(self):
        p = self.place()
        p.put("ann/x.mbox/mbox", b"x")
        os.symlink("/etc", os.path.join(p.exports, "etc"))
        os.symlink("/etc/hosts", os.path.join(p.exports, "ann/hosts.mbox"))
        os.symlink("/etc", os.path.join(p.exports, "ann/x.mbox/etc"))
        (e,), outside = exports.find(p.exports)
        self.assertEqual(([f[0] for f in e.files], outside), (["ann/x.mbox/mbox"], []))

    def test_the_mark_changes_with_the_files(self):
        p = self.place()
        full = p.put("ann/a.mbox", b"x")
        before = exports.find(p.exports)[0][0].mark
        self.assertEqual(before, exports.find(p.exports)[0][0].mark)
        os.utime(full, (1, 1))
        self.assertNotEqual(before, exports.find(p.exports)[0][0].mark)


class MailboxFiles(Test):
    def test_cut_anywhere(self):
        for box in (google(*SOME), mbox(*SOME)):
            whole = kept(cut(box))
            self.assertEqual([message.identity(k) for k in whole], [message.identity(message.as_kept(m)) for m in SOME])
            for at in range(1, len(box)):
                if kept(cut(box, at)) != whole:
                    self.fail(f"cut at {at}: {box[at - 40:at]!r} | {box[at:at + 40]!r}")
            r = random.Random(5)
            for _ in range(200):
                self.assertEqual(kept(cut(box, *(r.randrange(len(box)) for _ in range(r.randint(2, 9))))), whole)

    def test_bytes_one_by_one(self):
        box = google(*SOME)
        self.assertEqual(kept(cut(box, *range(1, len(box)))), kept(cut(box)))

    def test_only_a_real_separator_separates(self):
        for line, separate in ((b"From ann@example.com Fri Mar  7 14:32:00 2014\nSubject: x\n\ny\n", True), (b"From - Fri Mar  7 14:32:00 2014\nReceived: x\n\ny\n", True),
                               (b"From ann@example.com Fri Mar  7 14:32:00 2014 +0100\nSubject: x\n\ny\n", True), (b"From \"ann b\"@example.com Fri Mar 7 14:32 2014\nA: x\n\n", True),
                               (b"From ann@example.com Fri Mar  7 14:32:00 2014\nThis is text.\n", False), (b"From Monday Mar 3 we are away\nKey: under the mat\n", False),
                               (b"From me to you\nSubject: x\n", False), (b"From ann@example.com Fri Mar  7 14:32:00 2014\n", False)):
            box = mbox(mail("One")) + b"" + line
            self.assertEqual(len(cut(box)), 1 + separate, line)

    def test_googles_file_is_only_cut_at_googles_separators(self):
        inside = b"the old mailbox:\n\nFrom ann@example.com Fri Mar  7 14:32:00 2014\nSubject: x\n\ny\n"
        box = google(mail("One")) + google(mail("Two")).replace(b"Just a line.", inside) + google(mail("Three"))
        found = cut(box)
        self.assertEqual(len(found), 3)
        self.assertIn(b"Subject: x", found[1].raw)

    def test_separators_that_are_not_known(self):
        """The first line of such a file says what they look like. If even that is no use, reading ends, and says so."""
        three = [mail("One", "Yes.\n\nFrom now on\nNote: this is text\n"), mail("Two"), mail("Three")]
        for what, line in (("a date as in a header", "From %s 5 Jan 2015 10:00:00 +0100"), ("with a day", "From %s Mon, 5 Jan 2015 10:00:00 +0100"), ("only an address", "From %s"),
                           ("German days", "From %s Mo Jan  5 10:00:00 2015")):
            box = b"".join((line % f"{n}ann@example.com").encode() + b"\n" + m + b"\n" for n, m in enumerate(three))
            for at in (1, len(box) // 2, len(box) - 1):
                self.assertEqual([message.head_of(f.raw)["subject"] for f in cut(box, at)], ["One", "Two", "Three"], what)
        for box in (mbox(*three).replace(b"\n", b"\r"), b"From \nFrom \nFrom \n" * 50, b"From here on\nit is text\n" * 90, b"\n\n", b"From "):
            self.assertEqual(cut(box), [], box[:60])

    def test_something_before_the_first_header_line(self):
        for what, before in (("nothing", b""), ("an empty line", b"\n"), ("a strange line", b"Microsoft Mail Internet Headers Version 2.0\n"), ("an old one", b">From uucp Mon Jan  1 00:00:00 1990\n")):
            box = b"".join(b"From ann@example.com Fri Mar  7 14:32:00 2014\n" + before + mail(f"No {n}") + b"\n" for n in range(3))
            self.assertEqual(len(cut(box)), 3, what)
            self.assertEqual(len(cut(b"\xef\xbb\xbf\n" + box)), 3, what)

    def test_what_is_in_doubt_is_counted(self):
        for box, doubt in ((mbox(mail("One")) + b"From ann@example.com Fri Mar  7 14:32:00 2014\nThis is text.\n", 1), (google(mail("One")) + mbox(mail("Two")), 1), (mbox(*SOME), 0), (google(*SOME), 0)):
            m = exports._Mailbox("x.mbox", "x")
            self.assertGreater(len([*m.feed(box), *m.end()]), 0)
            self.assertEqual(m.in_doubt, doubt)

    def test_no_line_end_at_the_end(self):
        self.assertEqual(kept(cut(mbox(*SOME).rstrip(b"\n"))), kept(cut(mbox(*SOME))))

    def test_an_email_too_large_is_told_and_the_next_one_is_kept(self):
        before = exports.LARGEST, exports.BLOCK
        exports.LARGEST, exports.BLOCK = 50_000, 1000
        try:
            box = mbox(mail("One"), mail("Large", "x" * 70 + "\n" + "yyyy\n" * 40_000), mail("Three"))
            for size in (900, 7_777, 77_777, len(box)):
                found = cut(box, *range(size, len(box), size))
                self.assertEqual([(message.head_of(f.raw)["subject"], f.fault) for f in found], [("One", ""), ("Large", exports.TOO_LARGE), ("Three", "")], size)
        finally:
            exports.LARGEST, exports.BLOCK = before

    def test_memory_stays_small_when_a_file_is_no_mailbox(self):
        m = exports._Mailbox("x", "x")
        for _ in range(40):
            self.assertEqual([*m.feed(b"no email in here\n" * 60_000)], [])
            self.assertLess(len(m.buf), 3_000_000)


class Reading(Test):
    def read(self, files: dict) -> tuple[list[exports.Found], exports.Reader]:
        p = self.place()
        for path, data in files.items():
            p.put(f"ann/{path}", data)
        (e,), _ = exports.find(p.exports)
        r = exports.Reader(p.exports, e)
        r.check()
        found = [*r.emails()]
        self.assertEqual(r.done, r.total)
        return found, r

    def subjects(self, files: dict) -> list[str]:
        return [message.head_of(f.raw)["subject"] for f in self.read(files)[0]]

    def test_every_kind_of_export(self):
        box, names = google(*SOME), ["One", "Two", "Three", "Four", "Five", "Six"]
        for what, files in {
            "zip": {"takeout-20261224T101500Z-001.zip": zipped({BOX: box, "Takeout/archive_browser.html": b"<html>"})}, "stored": {"a.zip": zipped({BOX: box}, zipfile.ZIP_STORED)},
            "bzip2": {"a.zip": zipped({BOX: box}, zipfile.ZIP_BZIP2)}, "lzma": {"a.zip": zipped({BOX: box}, zipfile.ZIP_LZMA)},
            "tgz": {"takeout-20261224T101500Z-001.tgz": tgz({BOX: box})}, "a zip in a zip": {"iCloud Mail.zip": zipped({"iCloud Mail/Mail.zip": zipped({"Inbox.mbox": box})})},
            "a tgz in a zip": {"a.zip": zipped({"b.tgz": tgz({"Inbox.mbox": box})})}, "a plain file": {"Mail.mbox": box}, "from a Mac": {"Inbox.mbox/mbox": mbox(*SOME), "Inbox.mbox/table_of_contents": b"\0\1"},
            "single files": {f"Mail/{n}.eml": m for n, m in enumerate(SOME)}, "without an ending": {"Mail/Inbox": mbox(*SOME)}}.items():
            with self.subTest(what):
                self.assertEqual(self.subjects(files), names)

    def test_a_mailbox_file_cut_into_pieces(self):
        box = google(*SOME)
        a, b = len(box) // 3, len(box) // 3 * 2 + 1
        name = BOX.replace(".mbox", "-00%d.mbox")
        pieces = [zipped({name % (n + 1): x}) for n, x in enumerate((box[:a], box[a:b], box[b:]))]
        found, r = self.read({f"takeout-20261224T101500Z-00{n + 1}.zip": x for n, x in enumerate(pieces)})
        self.assertEqual((kept(found), r.notes), (kept(cut(box)), []))
        found, r = self.read({"takeout-20261224T101500Z-001.zip": pieces[0], "takeout-20261224T101500Z-003.zip": pieces[2]})
        self.assertEqual((r.export.missing, len(r.notes) > 0), (["2"], True))
        found, r = self.read({"takeout-20261224T101500Z-002.zip": pieces[1], "takeout-20261224T101500Z-003.zip": pieces[2]})
        self.assertTrue(any("begins in the middle" in n for n in r.notes), r.notes)
        found, r = self.read({"takeout-20261224T101500Z-001.zip": pieces[0], "takeout-20261224T101500Z-002.zip": pieces[1]})
        self.assertTrue(any("may be cut off" in n for n in r.notes), r.notes)

    def test_a_piece_that_is_not_there_is_told(self):
        box = google(*SOME)
        for names, gone in ((("All-001", "All-002", "All-003"), ""), (("All", "All-002", "All-003"), ""), (("All-002", "All-003"), "001"), (("All-001", "All-003"), "002"), (("All", "All-002", "All-005"), "003, 004")):
            _, r = self.read({"a.zip": zipped({f"Takeout/Mail/{n}.mbox": box for n in names})})
            self.assertEqual(r.notes, [f"All.mbox: piece {gone} is not there"] if gone else [], names)

    def test_mailboxes_with_numbers_are_no_pieces(self):
        for end in (b"", b"\n"):
            found, r = self.read({"a.zip": zipped({"m/Project-001.mbox": mbox(*SOME[:2]).rstrip(b"\n") + end, "m/Project-003.mbox": mbox(*SOME[2:4])})})
            self.assertEqual([(message.head_of(f.raw)["subject"], f.folder) for f in found], [("One", "Project-001"), ("Two", "Project-001"), ("Three", "Project-003"), ("Four", "Project-003")])
            self.assertFalse(any("missing" in n or "not there" in n for n in r.notes), r.notes)

    def test_a_packed_file_inside_does_not_stop_the_rest(self):
        locked = bytearray(zipped({"x.txt": b"abc"}))
        locked[6] |= 1
        locked[locked.find(b"PK\1\2") + 8] |= 1
        for name, data, says in (("Drive/old.zip", bytes(locked), "password"), ("Drive/old.zip", b"PK\3\4 cut off", "damaged"), ("Drive/old.tgz", tgz({"x": b"y" * 5000})[:60], "damaged"), ("Drive/old.tar", b"no tar", "damaged")):
            found, r = self.read({"takeout-20261224T101500Z-001.zip": zipped({"Takeout/" + name: data, BOX: google(*SOME), "Takeout/Z/after.eml": mail("After")})})
            self.assertEqual((len(found), len(r.notes)), (7, 1), name)
            self.assertIn(says, r.notes[0])
            self.assertIn(name, r.notes[0])

    def test_a_plain_file_that_was_not_copied_well(self):
        """There is no checksum in it, but some things can be told."""
        box = google(*SOME, *(with_file(f"No {n}", "a.bin", "image/png", random.Random(n).randbytes(9000)) for n in range(20)))
        half, third = box.index(b"\r\n", len(box) // 2) + 2, len(box) // 3
        for what, data, notes in (("whole", box, 0), ("cut at the end of a line", box[:half], 1), ("a hole", box[:third] + bytes(third) + box[2 * third:], 1)):
            _, r = self.read({"All.mbox": data})
            self.assertEqual(len(r.notes), notes, f"{what}: {r.notes}")

    def test_single_emails_that_were_not_copied_well(self):
        whole = with_file("Whole", "a.bin", "image/png", bytes(range(256)) * 60)
        for files, notes in (({"a/1.eml": whole, "a/2.eml": mail("Two")}, 0), ({"a/1.eml": whole[:9000], "a/2.eml": whole[:7000], "a/3.eml": whole}, 1), ({"a/1.eml": mail(text=b"x" * 5000 + bytes(9000))}, 1)):
            found, r = self.read(files)
            self.assertEqual((len(found), len(r.notes), r.loose), (len(files), notes, True), r.notes)
        _, r = self.read({"a/1.eml": whole[:9000], "a/2.eml": whole[:7000]})
        self.assertIn("a/1.eml and 1 more", r.notes[0])
        found, r = self.read({"a.zip": zipped({"1.eml": whole[:9000]})})                     # its checksum was right: so it came
        self.assertEqual((len(found), r.notes, r.loose), (1, [], False))

    def test_a_letter_that_begins_like_a_mailbox(self):
        found, r = self.read({"a.zip": zipped({"Takeout/Drive/letter": b"From my house to yours,\nhello.\n", BOX: google(*SOME)})})
        self.assertEqual((len(found), r.other, r.notes), (6, ["a.zip/Takeout/Drive/letter"], []))

    def test_names_in_old_letters(self):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz", format=tarfile.GNU_FORMAT, encoding="latin-1") as t:
            info = tarfile.TarInfo("m/Entwürfe/1.eml")
            info.size = len(SOME[0])
            t.addfile(info, io.BytesIO(SOME[0]))
        found, _ = self.read({"a.tgz": out.getvalue()})
        self.assertEqual([(f.folder, f.where) for f in found], [("Entwürfe", "a.tgz/m/Entwürfe/1.eml")])

    def test_mails_own_files_that_are_cut_off(self):
        m, notes = mail("Emlx", "line\n" * 200), b"<?xml version=\"1.0\"?><plist></plist>\n"
        for what, data in (("cut off", (b"%d\n" % len(m) + m)[:300]), ("too large a number", b"999999\n" + m + notes), ("too small a number", b"300\n" + m + notes), ("no number", m)):
            found, r = self.read({"INBOX.mbox/Messages/1.emlx": data})
            self.assertEqual((len(found), found[0].fault, len(r.notes)), (1, "", 1), what)
            self.assertTrue(what == "cut off" or m in found[0].raw, what)

    def test_mails_own_files_on_a_mac(self):
        m = mail("Emlx")
        found, _ = self.read({"V10/INBOX.mbox/x/Messages/1.emlx": b"%d\n" % len(m) + m + b"<?xml version=\"1.0\"?><plist></plist>\n", "V10/INBOX.mbox/x/Messages/2.partial.emlx": b"9\nSubject: x"})
        self.assertEqual([(f.folder, f.fault) for f in found], [("INBOX", ""), ("INBOX", "only a part of it was on that Mac")])
        self.assertEqual(kept(found)[0], m)

    def test_folders_become_labels(self):
        found, _ = self.read({"iCloud Mail.zip": zipped({"iCloud Mail/INBOX/1.eml": SOME[0], "iCloud Mail/Work/Old/2.eml": SOME[1], "iCloud Mail/Junk/3.eml": SOME[3], "iCloud Mail/Messages/4.eml": SOME[4],
                                                         "iCloud Mail/Family.mbox": mbox(SOME[5])})})
        self.assertEqual(sorted(exports.labels_of(f) for f in found), [([], False), (["Family"], False), (["INBOX"], False), (["Junk"], True), (["Old"], False)])

    def test_labels(self):
        for line, says, spam in (("Inbox,Opened", ["Inbox", "Opened"], False), ('"Work, old",Sent', ["Work, old", "Sent"], False), ("Spam,Unread", ["Spam", "Unread"], True),
                                 ("Not Spam,Spam talk", ["Not Spam", "Spam talk"], False), ("=?UTF-8?Q?Familie_M=C3=BCller,Inbox?=", ["Familie Müller", "Inbox"], False),
                                 ("Trips/2014,Trash", ["Trips/2014", "Trash"], False), ("", [], False), ('"a ""b""",c', ['a "b"', "c"], False)):
            (found,) = cut(google((line, SOME[0])))
            self.assertEqual(exports.labels_of(found), (says, spam), line)

    def test_a_label_line_that_was_cut_off(self):
        """It once stopped a whole import. So did one that is longer than Python's reader of such lines allows."""
        self.assertEqual(exports.labels_of(cut(mbox(b"Subject: x\nX-Gmail-Labels"))[0]), (["x"], False))
        self.assertEqual(exports.labels_of(cut(mbox(mail(x_gmail_labels="a" * 150_000)))[0]), (["x", "a" * 200], False))

    def test_only_googles_own_word_for_spam_counts_in_its_files(self):
        for labels in ("Junk", "Inbox,Bulk mail", "Junk E-mail"):
            self.assertFalse(exports.labels_of(cut(google((labels, SOME[0])))[0])[1], labels)

    def test_an_email_that_once_came_out_of_googles_file(self):
        """It still has Google's lines, but it lies in a mailbox of its own now."""
        (found,) = cut(mbox(b"X-GM-THRID: 12\nX-Gmail-Labels: Spam,Old label\n" + SOME[0]))
        self.assertEqual(exports.labels_of(found), (["x", "Spam", "Old label"], False))

    def test_labels_with_line_ends(self):
        self.assertEqual(exports.split_labels("Family\nand friends,Work"), ["Family and friends", "Work"])
        found, _ = self.read({"a.zip": zipped({"m/Family\rand friends/1.eml": SOME[0]})})
        self.assertEqual(exports.labels_of(found[0]), (["Family and friends"], False))

    def test_other_files_are_named(self):
        _, r = self.read({"a.zip": zipped({BOX: google(*SOME), "Takeout/Drive/holiday.jpg": b"x", "Takeout/archive_browser.html": b"x"})})
        self.assertEqual(r.other, ["a.zip/Takeout/Drive/holiday.jpg"])

    def test_files_that_may_hold_emails_but_cannot_be_read_are_told(self):
        """Whoever sees that all is well deletes the originals."""
        for name in ("Inbox.mbox.gz", "mail.tar.bz2", "All.mbox.001", "Outlook.PST", "takeout-20261224T101500Z-001.zip.crdownload", "mail.7z"):
            found, r = self.read({"b.zip": zipped({"m/" + name: b"x", BOX: google(*SOME)})})
            self.assertEqual((len(found), r.other), (6, ["b.zip/m/" + name]))
            self.assertEqual(r.notes, [f"b.zip/m/{name} may hold emails, but cannot be read here: only .zip, .tgz, .mbox, .eml and .emlx can"])
        _, r = self.read({"b.zip": zipped({"a.rar": b"x", "b.rar": b"x", "c.jpg": b"x", "d.mbox.txt.jpg": b"x"})})
        self.assertEqual([n.split(" may ")[0] for n in r.notes], ["b.zip/a.rar and 1 more"])

    def test_a_tgz_of_several_streams(self):
        """gzip files may be joined, and are one then."""
        whole = gzip.decompress(tgz({BOX: google(*SOME)}))
        self.assertEqual(len(self.subjects({"a.tgz": b"".join(gzip.compress(whole[at:at + 700]) for at in range(0, len(whole), 700))})), 6)

    def test_a_zip_in_a_tgz_is_told(self):
        found, r = self.read({"a.tgz": tgz({"b.zip": zipped({"x.mbox": google(*SOME)})})})
        self.assertEqual((found, len(r.notes)), ([], 1))

    # ---- faults

    def fault(self, name: str, data: bytes) -> str:
        with self.assertRaises(exports.Damaged) as e:
            self.read({name: data})
        return str(e.exception)

    def test_damaged_files_are_refused(self):
        r = random.Random(3)
        box = google(*SOME) + r.randbytes(20_000)
        for what, data in (("a.zip", zipped({BOX: box})), ("a.zip", zipped({BOX: box}, zipfile.ZIP_STORED)), ("a.zip", zipped({"in.zip": zipped({BOX: box})})), ("a.tgz", tgz({BOX: box}))):
            for part in (len(data) // 2, len(data) - 30, 10, 0):
                self.assertIn(what, self.fault(what, data[:part]), part)
            for at in (len(data) // 3, len(data) // 2):
                broken = bytearray(data)
                broken[at] ^= 255
                self.fault(what, bytes(broken))

    def test_a_locked_zip_is_told(self):
        data = bytearray(zipped({BOX: google(*SOME)}))
        for sign, place in ((b"PK\3\4", 6), (b"PK\1\2", 8)):
            data[data.find(sign) + place] |= 1
        self.assertIn("password", self.fault("a.zip", bytes(data)))

    def test_a_zip_packed_in_an_unknown_way_is_told(self):
        data = bytearray(zipped({BOX: google(*SOME)}))
        for sign, place in ((b"PK\3\4", 8), (b"PK\1\2", 10)):
            struct.pack_into("<H", data, data.find(sign) + place, 9)
        self.fault("a.zip", bytes(data))

    def test_taken_away_or_not_readable(self):
        p = self.place()
        full = p.put("ann/a.mbox", mbox(*SOME))
        (e,), _ = exports.find(p.exports)
        if os.getuid():
            os.chmod(full, 0)
            with self.assertRaisesRegex(exports.Damaged, "may not be read"):
                [*exports.Reader(p.exports, e).emails()]
        os.unlink(full)
        with self.assertRaisesRegex(exports.Damaged, "taken away"):
            [*exports.Reader(p.exports, e).emails()]

    def test_strange_names_in_a_zip(self):
        box = google(SOME[0])
        self.assertEqual(self.subjects({"a.zip": zipped({"../../../evil.mbox": box, "/abs/olute.mbox": box, "C:\\x\\y.mbox": box, "__MACOSX/._a.mbox": box, "ü/ñ.mbox": box})}), ["One"] * 4)

    def test_a_zip_with_the_same_name_twice(self):
        with contextlib.redirect_stderr(None), self.assertWarns(UserWarning):
            import io
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                z.writestr("a.mbox", google(SOME[0]))
                z.writestr("a.mbox", google(SOME[3]))
        self.assertEqual(self.subjects({"a.zip": out.getvalue()}), ["One", "Four"])

    def test_checksums_are_compared(self):
        """A flipped bit that still unpacks is found all the same."""
        box = google(*SOME)
        data = bytearray(zipped({BOX: box}, zipfile.ZIP_STORED))
        at = data.find(b"Just a line")
        data[at] ^= 1
        self.assertNotEqual(zlib.crc32(box), zlib.crc32(box.replace(b"Just", b"Kust", 1)))
        self.fault("a.zip", bytes(data))


if __name__ == "__main__":
    unittest.main()
