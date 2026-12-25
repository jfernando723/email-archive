"""Runs the walk in the Firefox installed on this Mac: no window, a profile of its own, removed at the end.

    firefox.py URL WIDTH HEIGHT light|dark PARTS.json FOLDER        the same as webkit.swift
"""

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

FIREFOX = "/Applications/Firefox.app/Contents/MacOS/firefox"


class Remote:
    """Firefox's own remote control: JSON with its length in front, over a socket."""

    def __init__(self, port):
        for _ in range(200):
            try:
                self.socket = socket.create_connection(("127.0.0.1", port), timeout=120)
                break
            except OSError:
                time.sleep(0.2)
        self.data, self.n = b"", 0
        self._read()

    def _read(self):
        while b":" not in self.data:
            self.data += self.socket.recv(65536)
        size, _, rest = self.data.partition(b":")
        while len(rest) < int(size):
            rest += self.socket.recv(1 << 20)
        self.data = rest[int(size):]
        return json.loads(rest[:int(size)])

    def __call__(self, name, **what):
        self.n += 1
        body = json.dumps([0, self.n, name, what]).encode()
        self.socket.sendall(b"%d:%s" % (len(body), body))
        while True:
            answer = self._read()
            if answer[0] == 1 and answer[1] == self.n:
                if answer[2]:
                    raise RuntimeError(f"{name}: {answer[2].get('message')}")
                return answer[3]


def main(url, width, height, colours, parts, folder):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    profile = tempfile.mkdtemp(prefix="email-archive-firefox-")
    with open(f"{profile}/user.js", "w") as f:
        for k, v in {"marionette.port": port, "app.update.disabledForTesting": True, "browser.shell.checkDefaultBrowser": False, "browser.aboutwelcome.enabled": False,
                     "browser.startup.homepage_override.mstone": "ignore", "startup.homepage_welcome_url": "", "datareporting.policy.dataSubmissionEnabled": False,
                     "toolkit.telemetry.reportingpolicy.firstRun": False, "layout.css.prefers-color-scheme.content-override": 0 if colours == "dark" else 1}.items():
            f.write(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n")
    program = subprocess.Popen([FIREFOX, "--headless", "--no-remote", "--marionette", "-profile", profile, "--width", width, "--height", height], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        do = Remote(port)
        do("WebDriver:NewSession", capabilities={})
        do("WebDriver:SetTimeouts", script=120000, pageLoad=30000)
        do("WebDriver:Navigate", url=url)
        edge = do("WebDriver:ExecuteScript", script="return [outerWidth - innerWidth, outerHeight - innerHeight]", args=[])["value"]
        do("WebDriver:SetWindowRect", width=int(width) + edge[0], height=int(height) + edge[1])
        with open(parts) as f:
            for name, script in json.load(f):
                wrapped = "const done = arguments[arguments.length - 1]; (async () => {" + script + "})().then(done, e => done('the script failed: ' + e));"
                said = do("WebDriver:ExecuteAsyncScript", script=wrapped, args=[], sandbox=None)["value"]
                with open(f"{folder}/{name}.png", "wb") as p:
                    p.write(base64.b64decode(do("WebDriver:TakeScreenshot", full=False)["value"]))
                print(json.dumps([name, said]), flush=True)
        do("Marionette:Quit", flags=["eForceQuit"])
    finally:
        try:
            program.wait(timeout=10)
        except subprocess.TimeoutExpired:
            program.kill()
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
