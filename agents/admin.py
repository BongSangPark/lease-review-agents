"""운영자 한 명의 로그인. 비밀번호는 해시만 환경변수에 두고, 로그인 상태는 서명한 쿠키로 확인한다."""

import hashlib
import hmac
import os
import secrets
import threading
import time

COOKIE = "lease_admin"
SESSION = 14 * 86400
WINDOW, TRIES = 600, 5  # 한 주소에서 10분에 다섯 번까지 틀릴 수 있다

_failed: list[tuple[float, str]] = []  # (시각, 주소). 메모리에만 둔다
HASHING = threading.Lock()  # 회원 로그인도 함께 쓴다. scrypt가 한 번에 16MB를 쓰므로 하나씩 계산한다


class TooMany(Exception):
    pass


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"


def matches(password: str, stored: str) -> bool:
    salt, expected = stored.split(":")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)), bytes.fromhex(expected))


def _stored() -> str:
    return os.getenv("ADMIN_PASSWORD_HASH", "")


def ready() -> bool:
    return bool(os.getenv("ADMIN_ID") and _stored())


def check(name: str, password: str, address: str) -> bool:
    """아이디와 비밀번호가 모두 맞는지 확인한다. 자주 틀린 주소는 잠시 막는다."""
    with HASHING:
        now = time.time()
        _failed[:] = [f for f in _failed if f[0] > now - WINDOW]
        if sum(a == address for _, a in _failed) >= TRIES:
            raise TooMany
        # 아이디가 틀려도 똑같이 계산해, 걸린 시간으로 아이디를 알아낼 수 없게 한다
        same = matches(password, _stored())
        if hmac.compare_digest(name.encode(), os.environ["ADMIN_ID"].encode()) and same:
            return True
        _failed.append((now, address))
        return False


def _sign(until: str) -> str:
    # 비밀번호를 바꾸면 해시가 달라져 전에 만든 로그인도 모두 풀린다
    return hmac.new(_stored().encode(), f"session:{until}".encode(), hashlib.sha256).hexdigest()


def issue() -> str:
    until = str(int(time.time()) + SESSION)
    return f"{until}.{_sign(until)}"


def valid(token: str) -> bool:
    until, _, signature = token.partition(".")
    if not ready() or not (until.isascii() and until.isdigit()):
        return False
    return hmac.compare_digest(signature.encode(), _sign(until).encode()) and int(until) > time.time()
