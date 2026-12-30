"""회원가입, 로그인, 비밀번호 찾기. 아이디, 메일 주소, 비밀번호 해시, 가입 시각만 SQLite에 둔다.

이름, 전화번호, 접속 주소, 검토한 계약서는 저장하지 않는다. 로그인 표시도 해시로만 두어 파일이 새어도 로그인에 쓸 수 없다.
"""

import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from email.message import EmailMessage
from pathlib import Path

from . import admin, feedback
from .config import ROOT

COOKIE = "lease_member"
SESSION = 14 * 86400
WINDOW, TRIES, ADDRESS_TRIES = 600, 5, 30  # 10분 동안 틀릴 수 있는 횟수: 한 주소에서 한 아이디, 한 주소 전체
SIGNUPS_PER_HOUR, SIGNUPS_PER_DAY = 30, 200  # 한 주소, 전체. 강의실은 여러 사람이 한 주소를 쓴다
MAILS_PER_INBOX, MAILS_PER_ADDRESS, MAILS_PER_DAY = 3, 10, 100  # 한 시간에 한 메일함, 한 접속 주소. 하루 전체
MIN_PASSWORD, MAX_EMAIL = 8, 100
RESERVED = {"admin", "administrator", "root", "master", "manager", "operator", "system", "webmaster"}
COMMON = {"password", "passw0rd", "password1", "12345678", "123456789", "1234567890", "87654321", "11223344", "qwertyui", "qwerty123",
          "qwer1234", "1q2w3e4r", "1q2w3e4r5t", "asdf1234", "abcd1234", "a1234567", "iloveyou", "dkssudgktpdy"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS members (id TEXT PRIMARY KEY, password TEXT NOT NULL, joined REAL NOT NULL, email TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, member TEXT NOT NULL REFERENCES members(id) ON DELETE CASCADE, until REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_member ON sessions(member);
"""
_NOBODY = admin.hash_password(secrets.token_hex(16))  # 없는 아이디도 똑같이 계산해, 걸린 시간으로 가입 여부를 알 수 없게 한다
_tries: list[tuple[float, str, str]] = []  # (시각, 주소, 아이디). 메모리에만 둔다. 가입 시도는 아이디가 빈칸이다
_mails: list[tuple[float, str, str]] = []  # (시각, 접속 주소, 메일). 메모리에만 둔다
_codes: dict[str, list] = {}  # 아이디: [확인번호, 끝나는 시각, 남은 횟수]. 메모리에만 둔다
log = logging.getLogger(__name__)


class Refused(Exception):
    """사용자에게 보여 줄 까닭과 HTTP 상태."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def path() -> Path:
    folder = os.getenv("STATE_DIRECTORY")
    return Path(os.getenv("MEMBERS_DB") or (Path(folder) if folder else ROOT) / "members.sqlite")


@contextmanager
def _open():
    with closing(sqlite3.connect(path(), timeout=5)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA secure_delete = ON")  # 탈퇴한 사람의 정보가 파일에 남지 않게 덮어쓴다
        db.executescript(SCHEMA)
        if "email" not in [column[1] for column in db.execute("PRAGMA table_info(members)")]:  # 메일을 받기 전에 만든 파일
            try:
                db.execute("ALTER TABLE members ADD COLUMN email TEXT NOT NULL DEFAULT ''")
            except sqlite3.OperationalError as error:  # 다른 요청이 먼저 추가했다
                if "duplicate column" not in str(error):
                    raise
        with db:
            yield db


def _key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _name(given: str) -> str:
    return given.strip().lower()


def _check_password(name: str, password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise Refused(422, f"비밀번호는 {MIN_PASSWORD}자 이상으로 정해 주세요.")
    if name in password.lower() or password.lower() in COMMON or len(set(password)) < 4:
        raise Refused(422, "짐작하기 쉬운 비밀번호입니다. 아이디가 들어가지 않은 다른 비밀번호로 정해 주세요.")


def _count(address: str, wanted, window: int) -> int:
    now = time.time()
    _tries[:] = [t for t in _tries if t[0] > now - 3600]
    return sum(at > now - window and a == address and wanted(n) for at, a, n in _tries)


def _start(db: sqlite3.Connection, name: str) -> str:
    token, now = secrets.token_urlsafe(32), time.time()
    db.execute("DELETE FROM sessions WHERE until < ?", (now,))
    db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (_key(token), name, now + SESSION))
    return token


def _verify(db: sqlite3.Connection, name: str, password: str, address: str) -> None:
    if _count(address, lambda n: n == name, WINDOW) >= TRIES or _count(address, bool, WINDOW) >= ADDRESS_TRIES:
        raise Refused(429, "여러 번 틀려 잠시 로그인할 수 없습니다. 10분 뒤에 다시 시도해 주세요.")
    found = db.execute("SELECT password FROM members WHERE id = ?", (name,)).fetchone()
    if not admin.matches(password, found[0] if found else _NOBODY) or not found:
        _tries.append((time.time(), address, name or "?"))
        raise Refused(401, "아이디나 비밀번호가 맞지 않습니다.")


def signup(given: str, email: str, password: str, address: str) -> str:
    name = _name(given)
    if not re.fullmatch(r"[a-z0-9_-]{4,20}", name):
        raise Refused(422, "아이디는 영문, 숫자, 밑줄(_), 붙임표(-)로 4자에서 20자까지 쓸 수 있습니다.")
    email = email.strip().lower()
    if len(email) > MAX_EMAIL or not feedback.EMAIL.fullmatch(email):
        raise Refused(422, "메일 주소를 다시 확인해 주세요. 비밀번호를 찾을 때 필요합니다.")
    _check_password(name, password)
    taken = Refused(409, "이미 쓰고 있거나 쓸 수 없는 아이디입니다. 다른 아이디로 정해 주세요.")
    with admin.HASHING:
        if _count(address, lambda n: not n, 3600) >= SIGNUPS_PER_HOUR:
            raise Refused(429, "가입 요청이 많아 잠시 받을 수 없습니다. 나중에 다시 시도해 주세요.")
        _tries.append((time.time(), address, ""))
        if name in RESERVED or name == os.getenv("ADMIN_ID", "").lower():
            raise taken
        with _open() as db:
            if db.execute("SELECT 1 FROM members WHERE id = ?", (name,)).fetchone():
                raise taken
            if db.execute("SELECT count(*) FROM members WHERE joined > ?", (time.time() - 86400,)).fetchone()[0] >= SIGNUPS_PER_DAY:
                raise Refused(429, "오늘은 가입을 더 받을 수 없습니다. 내일 다시 시도해 주세요.")
            db.execute("INSERT INTO members (id, password, joined, email) VALUES (?, ?, ?, ?)", (name, admin.hash_password(password), time.time(), email))
            return _start(db, name)


def login(given: str, password: str, address: str) -> str:
    name = _name(given)
    with admin.HASHING, _open() as db:
        _verify(db, name, password, address)
        return _start(db, name)


def current(token: str) -> dict | None:
    if not token:
        return None
    with _open() as db:
        found = db.execute("SELECT id, joined, email FROM sessions JOIN members ON id = member WHERE token = ? AND until > ?",
                           (_key(token), time.time())).fetchone()
    return {"id": found[0], "joined": found[1], "email": found[2]} if found else None


def logout(token: str) -> None:
    if token:
        with _open() as db:
            db.execute("DELETE FROM sessions WHERE token = ?", (_key(token),))


def _replace(db: sqlite3.Connection, name: str, new: str) -> str:
    db.execute("UPDATE members SET password = ? WHERE id = ?", (admin.hash_password(new), name))
    db.execute("DELETE FROM sessions WHERE member = ?", (name,))
    return _start(db, name)


def forgot(given: str, email: str, address: str) -> EmailMessage | None:
    """아이디와 메일이 모두 맞을 때만 보낼 메일을 돌려준다. 맞는지는 요청한 사람에게 알리지 않는다."""
    if not feedback.mail_ready():
        raise Refused(503, "아직 비밀번호 찾기 메일을 보낼 수 없습니다. 나중에 다시 시도해 주세요.")
    name, email, now = _name(given), email.strip().lower(), time.time()
    with admin.HASHING:
        _mails[:] = [m for m in _mails if m[0] > now - 86400]
        recent = [m for m in _mails if m[0] > now - 3600]
        if (len(_mails) >= MAILS_PER_DAY or sum(a == address for _, a, _ in recent) >= MAILS_PER_ADDRESS
                or sum(e == email for _, _, e in recent) >= MAILS_PER_INBOX):
            raise Refused(429, "확인번호를 여러 번 요청해 잠시 보낼 수 없습니다. 한 시간 뒤에 다시 시도해 주세요.")
        _mails.append((now, address, email))
        with _open() as db:
            if not email or not db.execute("SELECT 1 FROM members WHERE id = ? AND email = ?", (name, email)).fetchone():
                return None
        code = f"{secrets.randbelow(10**6):06}"
        for old in [n for n, (_, until, _) in _codes.items() if until < now]:
            del _codes[old]
        _codes[name] = [code, now + WINDOW, TRIES]
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = os.environ["MAIL_ADDRESS"], email, "[전월세 계약서 검토] 비밀번호 확인번호"
    message.set_content(f"아이디: {name}\n확인번호: {code}\n\n10분 안에 비밀번호 찾기 화면에 적어 주세요.\n"
                        "요청한 적이 없다면 이 메일을 무시하세요. 비밀번호는 바뀌지 않습니다.\n")
    return message


def post(message: EmailMessage) -> None:
    """응답을 보낸 뒤에 실행한다. 걸린 시간이나 실패로 가입 여부가 드러나지 않게 한다."""
    try:
        feedback.deliver(message)
    except Exception as error:  # noqa: BLE001 — 메일 주소가 섞일 수 있어 종류만 남긴다
        log.error("reset mail failed: %s", type(error).__name__)


def reset(given: str, code: str, new: str) -> str:
    name = _name(given)
    _check_password(name, new)
    with admin.HASHING, _open() as db:
        found = _codes.get(name)
        if found and found[1] > time.time() and found[2] > 0:
            found[2] -= 1
            if hmac.compare_digest(code.strip().encode(), found[0].encode()):
                del _codes[name]
                return _replace(db, name, new)
        raise Refused(422, "확인번호가 맞지 않거나 시간이 지났습니다. 다시 받아 주세요.")


def change_password(name: str, password: str, new: str, address: str) -> str:
    """로그인해 둔 다른 기기는 모두 로그아웃된다."""
    _check_password(name, new)
    with admin.HASHING, _open() as db:
        _verify(db, name, password, address)
        return _replace(db, name, new)


def leave(name: str, password: str, address: str) -> None:
    with admin.HASHING, _open() as db:
        _verify(db, name, password, address)
        db.execute("DELETE FROM members WHERE id = ?", (name,))
        _codes.pop(name, None)


def count() -> int:
    with _open() as db:
        return db.execute("SELECT count(*) FROM members").fetchone()[0]
