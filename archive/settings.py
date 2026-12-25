"""The password, and who is signed in. One password opens everything.

It is chosen the first time the page is opened. Forgotten: make a folder named RESET PASSWORD
inside EmailArchive/mail with File Station, and the page asks for a new one. That gives nobody
anything new: whoever can make that folder can already read the emails in it.

What is stored is a salted scrypt hash. What a browser holds is a cookie signed with a secret
that is made anew with every password, so choosing a new password signs everybody out.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

COOKIE = "email_archive"
DAYS = 90                                                            # signed in for this long after the last visit
SHORTEST, LONGEST = 8, 256
RESET = "RESET PASSWORD"
_N, _R, _P = 2 ** 14, 8, 1                                           # 16 MB of memory for each guess


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8", "replace"), salt=salt, n=_N, r=_R, p=_P, dklen=32)


def wrong_with(password) -> str:
    """Why a new password will not do, or ""."""
    if not isinstance(password, str) or len(password) < SHORTEST:
        return f"The password needs at least {SHORTEST} characters."
    return f"The password can have at most {LONGEST} characters." if len(password) > LONGEST else ""


class Settings:
    def __init__(self, index_dir: str, mail: str):
        self._file, self._mail = os.path.join(index_dir, "settings.json"), mail
        self._lock = threading.Lock()
        try:
            with open(self._file, encoding="utf-8") as f:
                self._now = json.load(f)
        except (OSError, ValueError):
            self._now = {}
        self._wrong, self._wait_until = 0, 0.0

    def _save(self, **new) -> None:
        now = self._now | new
        part = self._file + ".part"
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(now, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, self._file)
        self._now = now

    # ---- the password

    @property
    def is_set(self) -> bool:
        self._look_for_reset()
        return bool(self._now.get("password"))

    def choose(self, password: str) -> None:
        salt = secrets.token_bytes(16)
        with self._lock:
            self._save(password=[base64.b64encode(salt).decode(), base64.b64encode(_hash(password, salt)).decode()],
                       secret=secrets.token_hex(32))

    def choose_first(self, password: str) -> bool:
        """Only while there is none: of two people who try at once, one gets it."""
        salt = secrets.token_bytes(16)
        with self._lock:
            if self._now.get("password"):
                return False
            self._save(password=[base64.b64encode(salt).decode(), base64.b64encode(_hash(password, salt)).decode()],
                       secret=secrets.token_hex(32))
            return True

    def seconds_to_wait(self) -> int:
        """After five wrong ones, each further try has to wait: 1 second, 2, 4, up to a minute."""
        return max(0, int(self._wait_until - time.monotonic() + 0.999))

    def is_right(self, password) -> bool:
        with self._lock:                                             # one at a time, so that guesses cannot be made side by side
            if self.seconds_to_wait():
                return False
            salt, digest = (base64.b64decode(x) for x in self._now.get("password") or ("", ""))
            right = bool(digest) and isinstance(password, str) and len(password) <= LONGEST and hmac.compare_digest(_hash(password, salt), digest)
            self._wrong = 0 if right else self._wrong + 1
            if self._wrong >= 5:
                self._wait_until = time.monotonic() + min(60, 2 ** (self._wrong - 5))
            return right

    def _look_for_reset(self) -> None:
        folder = os.path.join(self._mail, RESET)
        try:
            s = os.stat(folder)
            os.listdir(folder)                                       # a folder, and nothing else, counts
        except OSError:
            return
        which = [s.st_ino, s.st_ctime_ns]
        with self._lock:
            if self._now.get("reset") != which:                      # the same folder counts once, should it not go away
                self._save(password=None, secret=secrets.token_hex(32), reset=which)
        try:
            os.rmdir(folder)
        except OSError:
            pass

    # ---- who is signed in

    def _sign(self, text: str) -> str:
        return hmac.new(self._now.get("secret", "").encode(), text.encode(), hashlib.sha256).hexdigest()

    def cookie(self) -> str:
        text = f"{int(time.time()) + DAYS * 86400}.{secrets.token_hex(8)}"
        return f"{text}.{self._sign(text)}"

    def signed_in(self, cookie: str) -> int:
        """How many seconds the cookie is still good for; 0 if it is not."""
        text, _, sign = cookie.rpartition(".")
        until = text.partition(".")[0]
        if not self._now.get("secret") or not self._now.get("password") or not until.isascii() or not until.isdigit() or len(until) > 12:
            return 0
        if not hmac.compare_digest(sign.encode("utf-8", "replace"), self._sign(text).encode()):
            return 0
        return max(0, int(until) - int(time.time()))
