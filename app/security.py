"""Password hashing, sessions, login rate limiting and token encryption."""
import base64
import hashlib
import hmac
import secrets
import time
from collections import deque

from cryptography.fernet import Fernet, InvalidToken

# scrypt parameters (memory-hard; ~16 MiB per hash)
_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_b64, digest_b64 = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    salt = base64.b64decode(salt_b64)
    expected = base64.b64decode(digest_b64)
    actual = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return hmac.compare_digest(actual, expected)


class TokenVault:
    """Encrypts Teller access tokens before they touch the database."""

    def __init__(self, key: str):
        self._fernet = Fernet(key.encode())

    def encrypt(self, token: str) -> str:
        return self._fernet.encrypt(token.encode()).decode()

    def decrypt(self, blob: str) -> str:
        try:
            return self._fernet.decrypt(blob.encode()).decode()
        except InvalidToken as exc:
            raise RuntimeError("Could not decrypt a stored token. Was ENCRYPTION_KEY changed?") from exc


class Sessions:
    """In-memory sessions. Restarting the server logs everyone out, which is fine for one user."""

    TTL_SECONDS = 30 * 24 * 3600

    def __init__(self):
        self._sessions: dict[str, float] = {}

    def create(self) -> str:
        sid = secrets.token_urlsafe(32)
        self._sessions[sid] = time.time() + self.TTL_SECONDS
        return sid

    def valid(self, sid: str | None) -> bool:
        if not sid:
            return False
        expires = self._sessions.get(sid)
        if expires is None or expires < time.time():
            self._sessions.pop(sid, None)
            return False
        return True

    def destroy(self, sid: str | None) -> None:
        if sid:
            self._sessions.pop(sid, None)


class LoginLimiter:
    """Allow at most `limit` failed logins per `window` seconds (across all clients)."""

    def __init__(self, limit: int = 10, window: int = 900):
        self.limit, self.window = limit, window
        self._failures: deque[float] = deque()

    def _trim(self) -> None:
        cutoff = time.time() - self.window
        while self._failures and self._failures[0] < cutoff:
            self._failures.popleft()

    def blocked(self) -> bool:
        self._trim()
        return len(self._failures) >= self.limit

    def record_failure(self) -> None:
        self._failures.append(time.time())
