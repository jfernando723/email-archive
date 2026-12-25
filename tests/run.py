"""Runs the tests side by side, and shows what went wrong: python3 tests/run.py [name ...]

A name is that of a test file, with or without "test_": "import search" runs test_import.py and test_search.py.
Each group (class) of tests is a program of its own. How many tests there are is counted before, so that none can
be left out unnoticed.
"""

import collections
import concurrent.futures
import os
import re
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LONG_ONES = ("Family", "Watching", "Size", "Interrupted", "Stopping", "Signing", "Trouble", "Large")          # begin with these


def groups(names: list[str]) -> list[tuple[str, int]]:
    """The groups in these files, or in all of them, and how many tests are in each."""
    def each(found):
        for x in found:
            yield from each(x) if isinstance(x, unittest.TestSuite) else (x,)
    count: collections.Counter = collections.Counter()
    for file in names or sorted(f[:-3] for f in os.listdir(HERE) if f.startswith("test_") and f.endswith(".py")):
        for test in each(unittest.defaultTestLoader.loadTestsFromName(file)):
            if type(test).__name__ == "_FailedTest":
                sys.exit(f"{file} cannot be read: {test._exception}")
            count[f"{type(test).__module__}.{type(test).__qualname__}"] += 1
    return sorted(count.items(), key=lambda g: (g[0].split(".")[1] not in LONG_ONES, g[0]))


def run(group: tuple[str, int]) -> tuple[bool, str, float]:
    began = time.monotonic()
    done = subprocess.run([sys.executable, "-W", "ignore::ResourceWarning", "-m", "unittest", group[0]], env=os.environ | {"PYTHONPATH": HERE},
                          cwd=os.path.dirname(HERE), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    ran = re.search(r"(?m)^Ran (\d+) test", done.stdout)
    return done.returncode == 0 and bool(ran) and int(ran[1]) == group[1], done.stdout, time.monotonic() - began


def main() -> int:
    began, wrong = time.monotonic(), 0
    all_ = groups(["test_" + n.removeprefix("test_") for n in sys.argv[1:]])
    with concurrent.futures.ThreadPoolExecutor(max(2, os.cpu_count() or 2)) as pool:
        for (name, n), (right, said, took) in zip(all_, pool.map(run, all_), strict=True):
            wrong += not right
            print(f"{'ok   ' if right else 'WRONG'} {name:32} {n:3} tests {took:5.1f} s", flush=True)
            if not right:
                print(said, flush=True)
    print(f"{sum(n for _, n in all_)} tests, {time.monotonic() - began:.0f} s: " + ("all is well" if not wrong else f"{wrong} of {len(all_)} groups went wrong"))
    return 1 if wrong or not all_ else 0


if __name__ == "__main__":
    sys.exit(main())
