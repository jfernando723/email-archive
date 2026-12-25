"""The words inside attachments."""

import io
import os
import random
import shutil
import subprocess
import tracemalloc
import unittest
import zipfile

import samples
from support import Test, within, zipped

from archive import textof


class Words(Test):
    def test_office_files(self):
        odt = zipped({"content.xml": "<office:text><text:p>Leaf &amp; tree</text:p><text:p>Second</text:p></office:text>", "styles.xml": "<x>no</x>"})
        pptx = zipped({"ppt/slides/slide1.xml": "<a:p><a:r><a:t>First</a:t></a:r></a:p>", "ppt/slides/slide2.xml": "<a:t>Next slide</a:t>", "ppt/theme/theme1.xml": "<a:t>no</a:t>"})
        for name, data, words in (("a.docx", samples.docx("Owl: brown", "Fox"), ("Owl: brown", "Fox")), ("a.xlsx", samples.xlsx("Roof repair", "Holiday"), ("Roof repair", "Holiday")),
                                  ("a.odt", odt, ("Leaf & tree", "Second")), ("a.pptx", pptx, ("First", "Next slide"))):
            text = textof.words(name, "application/octet-stream", data)
            for w in words:
                self.assertIn(w, text, name)

    def test_plain_ones(self):
        for name, kind, data, word in (("a.txt", "text/plain", "Grüße".encode(), "Grüße"), ("a.csv", "text/csv", "a;Grüße".encode("cp1252"), "Grüße"), ("a.html", "text/html", b"<p>seen</p><script>no</script>", "seen"),
                                       ("a.txt", "text/plain", "\ufeffwide".encode("utf-16-le"), "wide"), ("a.rtf", "application/rtf", rb"{\rtf1\ansi\deff0 {\fonttbl{\f0 Arial;}}Caf\'e9 \b bold\b0\par next}", "Café"),
                                       ("a.ics", "text/calendar", b"BEGIN:VCALENDAR\nSUMMARY:Party\n", "Party"), ("a.doc", "application/msword", b"\xd0\xcf\x11\xe0" + b"\0" * 99 + b"An old letter to the bank" + b"\0" * 99, "old letter"),
                                       ("a.doc", "application/msword", b"\xd0\xcf\x11\xe0" + b"\1" * 99 + "Wide old letter here".encode("utf-16-le") + b"\0" * 99, "Wide old letter")):
            self.assertIn(word, textof.words(name, kind, data), name)

    def test_what_has_no_words(self):
        for name, kind in (("a.jpg", "image/jpeg"), ("a.zip", "application/zip"), ("a.bin", "application/octet-stream"), ("", "")):
            self.assertEqual(textof.words(name, kind, random.Random(1).randbytes(5000)), "", name)

    def test_broken_ones_are_no_fault(self):
        r = random.Random(7)
        whole = {"a.docx": samples.docx("word " * 50), "a.xlsx": samples.xlsx(*"abcdef"), "a.rtf": rb"{\rtf1 hello \u8364? \bin99999 x}" * 9, "a.pdf": samples.pdf("Hello", "there"), "a.doc": b"\xd0\xcf\x11\xe0" + r.randbytes(3000)}
        for name, data in whole.items():
            for _ in range(8 if name == "a.pdf" else 150):
                broken = bytearray(data[:r.randint(0, len(data))])
                for _ in range(r.randint(0, 9)):
                    if broken:
                        broken[r.randrange(len(broken))] = r.randrange(256)
                textof.words(name, "", bytes(broken))

    def test_a_small_file_that_unpacks_to_a_huge_one(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            with z.open("word/document.xml", "w") as f:
                for _ in range(300):
                    f.write(b"<w:t>x</w:t>" * 90_000)
        with within(3):
            self.assertLessEqual(len(textof.words("a.docx", "", out.getvalue())), textof.MOST)
        with within(3):
            textof.words("a.rtf", "", b"{\\rtf1" + b"{" * 500_000)
            textof.words("a.html", "text/html", b"<" * 2_000_000)
            textof.words("a.docx", "", zipped({"word/document.xml": b"<w:tab " * 2_000_000}))

    def test_an_office_file_read_in_pieces(self):
        for name, data in (("a.docx", samples.docx("Owl: brown", "Grüße aus Köln", *(f"line {n}" for n in range(99)))), ("a.xlsx", samples.xlsx("Roof repair", "Holiday", *(f"cell {n}" for n in range(99)))),
                           ("a.xlsx", zipped({"xl/worksheets/sheet1.xml": '<row><c t="inlineStr"><is><t>typed words</t></is></c><c><f>A1</f><v>123456</v></c></row>' * 60}))):
            whole, before = textof.words(name, "", data), textof.AT_ONCE
            self.assertGreater(len(whole), 500)
            self.assertNotIn("123456", whole)
            try:
                for textof.AT_ONCE in (60, 61, 200):
                    self.assertEqual(textof.words(name, "", data), whole, name)
            finally:
                textof.AT_ONCE = before

    def memory(self, name: str, data: bytes) -> tuple[str, int]:
        tracemalloc.start()
        try:
            with within(2):
                return textof.words(name, "", data), tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    def test_files_that_are_one_long_text(self):
        """Such a file once took thirty times its size in memory."""
        words, peak = self.memory("a.msg", "Hello words ".encode("utf-16-le") * 300_000)
        self.assertLessEqual(len([w for w in words.split() if w not in ("Hello", "words")]), 1)      # the end may be cut
        self.assertLess(peak, 40_000_000)
        for text in ("\U0001F600" + "a" * 50_000_000, "&amp;" * 9_000_000):
            words, peak = self.memory("a.docx", zipped({"word/document.xml": f"<w:t>{text}</w:t>"}))
            self.assertEqual(len(words), textof.MOST)
            self.assertLess(peak, 90_000_000)

    @unittest.skipUnless(os.path.exists("/proc/self/oom_score_adj"), "only on Linux")
    def test_what_has_to_go_when_the_memory_runs_out(self):
        says = subprocess.run(["cat", "/proc/self/oom_score_adj"], preexec_fn=textof._limits, capture_output=True, text=True)
        self.assertEqual(says.stdout.strip(), "1000", says.stderr)

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext is not here")
    def test_pdf(self):
        self.assertIn("Seat 14A (window)", textof.words("ticket.pdf", "application/pdf", samples.pdf("Northwind Air", "Seat 14A (window)")))
        self.assertIn("Northwind", textof.words("no ending", "application/octet-stream", samples.pdf("Northwind Air")))
        self.assertEqual(textof.words("a.pdf", "application/pdf", b"%PDF-1.4 nonsense"), "")


if __name__ == "__main__":
    unittest.main()
