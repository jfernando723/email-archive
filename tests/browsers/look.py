"""Walks through the page in Safari's engine and in Firefox, at the size of a Mac, a tablet and a phone.

    python3 tests/browsers/look.py [FOLDER] [safari|firefox]

On a Mac only, by hand, before a new version goes out: the container that builds the image has no browser.
It makes the made-up family's archive in a temporary folder, lets walk.js walk through it, prints what was
right and wrong, and leaves the pictures in FOLDER (or in the temporary folder, which is then kept).
"""

import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import samples  # noqa: E402
from support import Place  # noqa: E402
from test_server import WORD, Serving, until  # noqa: E402

LOOKS = [("safari", 390, 844, "light"), ("safari", 1440, 900, "dark"), ("safari", 820, 1180, "light"), ("firefox", 1440, 900, "light"), ("firefox", 700, 900, "dark")]


def walk() -> list:
    with open(f"{HERE}/walk.js") as f:
        parts = re.split(r"(?m)^//// (.*)\n", f.read())[1:]
    named = list(zip(parts[::2], parts[1::2], strict=True))
    words = f"const WORD = {json.dumps(WORD)}, WRONG = 'not it';\n"
    return [[name, words + named[0][1] + "t.said = [];\n" + code + "\nreturn JSON.stringify(t.said);"] for name, code in named[1:]]


def main(folder: str = "", only: str = "") -> int:
    work = tempfile.mkdtemp(prefix="email-archive-look-")
    folder = os.path.abspath(folder or f"{work}/pictures")
    with open(f"{work}/parts.json", "w") as f:
        json.dump(walk(), f)
    safari = f"{work}/webkit"
    if only != "firefox":
        subprocess.run(["xcrun", "swiftc", "-swift-version", "5", "-O", "-o", safari, f"{HERE}/webkit.swift", "-framework", "Cocoa", "-framework", "WebKit"], check=True)

    first = Place()
    samples.main(first.root)
    s = Serving(first, 0.2).sign_in()
    until(lambda: len(s.json("/api/imports")["done"]) == 5 and not s.json("/api/state")["doing"], 120)
    s.stop()

    def look(browser, width, height, colours):
        place = Place()                                     # each has a server and an archive of its own
        for a, b in ((first.exports, place.exports), (first.mail, place.mail), (first.index, place.index)):
            shutil.copytree(a, b, dirs_exist_ok=True)
        s = Serving(place)
        try:
            out = f"{folder}/{browser} {width}x{height} {colours}"
            os.makedirs(out, exist_ok=True)
            program = [safari] if browser == "safari" else [sys.executable, f"{HERE}/firefox.py"]
            r = subprocess.run([*program, f"http://127.0.0.1:{s.port}/", str(width), str(height), colours, f"{work}/parts.json", out], capture_output=True, text=True, timeout=300)
            return [json.loads(line) for line in r.stdout.splitlines() if line.startswith("[")], r.stderr
        finally:
            s.stop()
            place.close()

    wrong = 0
    looks = [x for x in LOOKS if only in ("", x[0])]
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for look_, (said, errors) in zip(looks, pool.map(lambda x: look(*x), looks), strict=True):
            print(f"\n{look_[0]}, {look_[1]} by {look_[2]}, {look_[3]}")
            right = 0
            for name, answer in said:
                checks = json.loads(answer) if answer.startswith("[") else [[False, answer, ""]]
                if [True, "asleep", ""] in checks:
                    checks.remove([True, "asleep", ""])
                    print("  (the screen is asleep, so nothing could be seen sliding in)")
                for ok, what, detail in checks:
                    right += ok
                    if not ok:
                        wrong += 1
                        print(f"  WRONG  {name}: {what}{f' ({detail})' if detail else ''}")
            if len(said) != len(walk()):
                wrong += 1
                print(f"  WRONG  it ended after {len(said)} of {len(walk())} parts {errors[-400:]}")
            print(f"  {right} things were right")
    first.close()
    print(f"\npictures: {folder}\n" + ("all is well" if not wrong else f"{wrong} went wrong"))
    return 1 if wrong else 0


if __name__ == "__main__":
    kinds = [a for a in sys.argv[1:] if a in ("safari", "firefox")]
    sys.exit(main(next((a for a in sys.argv[1:] if a not in kinds), ""), kinds[0] if kinds else ""))
