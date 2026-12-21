"""Username / password login for the web UI.

* ``UserStore``: a JSON file (``configs/web_users.json`` by default, not in git) holding one
  scrypt hash per user; never a plain password. Create or change a user with
  ``python kcauto/kcauto_web.py --set-password NAME``.
* ``SessionStore``: logged-in sessions, kept in memory (restarting the server logs everyone
  out). Each session has its own CSRF token that the page sends back in ``X-CSRF-Token``.
* ``LoginLimiter``: after ``MAX_FAILURES`` failed logins for the same user name or from the
  same address within ``FAILURE_WINDOW`` seconds, further logins are refused for ``LOCK_SECONDS``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
MIN_PASSWORD_LENGTH = 8

SESSION_IDLE_SECONDS = 12 * 3600
SESSION_MAX_SECONDS = 7 * 24 * 3600

MAX_FAILURES = 5
FAILURE_WINDOW = 15 * 60
LOCK_SECONDS = 15 * 60


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str, *, salt: Optional[bytes] = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        got = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


# a hash to check against when the user does not exist, so both cases take the same time
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


class UserStore:
    def __init__(self, path: str | os.PathLike) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self) -> dict[str, str]:
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return {}
        users = data.get("users") if isinstance(data, dict) else None
        if not isinstance(users, dict):
            raise ValueError(f'{self.path}: expected {{"users": {{name: hash}}}}')
        return {str(k): str(v) for k, v in users.items()}

    def names(self) -> list[str]:
        return sorted(self._load())

    def has_users(self) -> bool:
        return bool(self._load())

    def verify(self, name: str, password: str) -> bool:
        stored = self._load().get(name)
        ok = verify_password(password, stored or _DUMMY_HASH)
        return ok and stored is not None

    def set_password(self, name: str, password: str) -> None:
        name = name.strip()
        if not name or any(c.isspace() for c in name):
            raise ValueError("user name must be non-empty and have no spaces")
        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(
                f"password must be at least {MIN_PASSWORD_LENGTH} characters"
            )
        with self._lock:
            users = self._load()
            users[name] = hash_password(password)
            self._write(users)

    def remove(self, name: str) -> bool:
        with self._lock:
            users = self._load()
            if users.pop(name, None) is None:
                return False
            self._write(users)
            return True

    def _write(self, users: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".web_users.")
        try:
            os.chmod(tmp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"users": users}, f, indent=2, ensure_ascii=False)
                f.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            _unlink_quietly(tmp)
            raise


def _unlink_quietly(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


@dataclass
class Session:
    user: str
    csrf: str
    created: float
    seen: float


@dataclass
class SessionStore:
    idle_seconds: float = SESSION_IDLE_SECONDS
    max_seconds: float = SESSION_MAX_SECONDS
    clock: Callable[[], float] = time.monotonic
    _sessions: dict[str, Session] = field(default_factory=dict)

    def create(self, user: str) -> tuple[str, Session]:
        self._expire()
        sid = secrets.token_urlsafe(32)
        now = self.clock()
        session = Session(
            user=user, csrf=secrets.token_urlsafe(32), created=now, seen=now
        )
        self._sessions[sid] = session
        return sid, session

    def get(self, sid: Optional[str]) -> Optional[Session]:
        if not sid:
            return None
        session = self._sessions.get(sid)
        if session is None:
            return None
        now = self.clock()
        if (
            now - session.seen > self.idle_seconds
            or now - session.created > self.max_seconds
        ):
            self._sessions.pop(sid, None)
            return None
        session.seen = now
        return session

    def delete(self, sid: Optional[str]) -> None:
        if sid:
            self._sessions.pop(sid, None)

    def delete_user(self, user: str) -> None:
        for sid in [s for s, v in self._sessions.items() if v.user == user]:
            self._sessions.pop(sid, None)

    def _expire(self) -> None:
        now = self.clock()
        for sid, s in list(self._sessions.items()):
            if now - s.seen > self.idle_seconds or now - s.created > self.max_seconds:
                self._sessions.pop(sid, None)


@dataclass
class LoginLimiter:
    max_failures: int = MAX_FAILURES
    window: float = FAILURE_WINDOW
    lock_seconds: float = LOCK_SECONDS
    clock: Callable[[], float] = time.monotonic
    _failures: dict[str, list[float]] = field(default_factory=dict)
    _locked_until: dict[str, float] = field(default_factory=dict)

    def retry_after(self, *keys: str) -> float:
        """Seconds until a login with these keys is allowed again (0: allowed now)."""
        now = self.clock()
        wait = 0.0
        for key in keys:
            until = self._locked_until.get(key, 0.0)
            if until > now:
                wait = max(wait, until - now)
            elif key in self._locked_until:
                del self._locked_until[key]
        return wait

    def failed(self, *keys: str) -> int:
        """Record a failure; returns how many tries are left before the lock (0: locked)."""
        now = self.clock()
        left = self.max_failures
        for key in keys:
            recent = [t for t in self._failures.get(key, []) if now - t < self.window]
            recent.append(now)
            if len(recent) >= self.max_failures:
                self._locked_until[key] = now + self.lock_seconds
                recent = []
            self._failures[key] = recent
            left = min(left, self.max_failures - len(recent)) if recent else 0
        return left

    def succeeded(self, *keys: str) -> None:
        for key in keys:
            self._failures.pop(key, None)


class Auth:
    """Everything the server needs for password login."""

    COOKIE = "kcauto_session"
    CSRF_HEADER = "x-csrf-token"

    def __init__(
        self,
        users: UserStore,
        *,
        sessions: Optional[SessionStore] = None,
        limiter: Optional[LoginLimiter] = None,
    ) -> None:
        self.users = users
        self.sessions = sessions or SessionStore()
        self.limiter = limiter or LoginLimiter()
