"""문의/개선을 운영자의 텔레그램과 메일로 보낸다. 서버에는 저장하지 않는다."""

import json
import logging
import os
import re
import smtplib
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

MIN_CHARS, MAX_CHARS, MAX_CONTACT = 5, 1000, 100
WINDOW, PER_ADDRESS, PER_DAY = 600, 5, 50
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
SEOUL = timezone(timedelta(hours=9))

log = logging.getLogger(__name__)
_recent: list[tuple[float, str]] = []  # (시각, 주소). 메모리에만 두고 하루가 지나면 지운다
_lock = threading.Lock()


class TooMany(Exception):
    pass


def _channels() -> list:
    """설정된 전송 방법."""
    found = []
    if os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
        found.append(telegram)
    if mail_ready():
        found.append(mail)
    return found


def ready() -> bool:
    return bool(_channels())


def _count(address: str, now: float) -> None:
    """누구나 쓸 수 있으므로 한 주소와 하루 전체에 한도를 둔다."""
    with _lock:
        _recent[:] = [r for r in _recent if r[0] > now - 86400]
        if len(_recent) >= PER_DAY or sum(a == address and at > now - WINDOW for at, a in _recent) >= PER_ADDRESS:
            raise TooMany
        _recent.append((now, address))


def telegram(text: str, contact: str, when: str) -> None:
    # 휴대폰 알림은 앞부분만 보여 주므로 내용을 맨 앞에 둔다
    lines = [f"📮 계약서 문의: {text}", "", f"연락처: {contact or '적지 않음'}", when]
    body = {"chat_id": int(os.environ["TELEGRAM_CHAT_ID"]), "text": "\n".join(lines), "link_preview_options": {"is_disabled": True}}
    request = urllib.request.Request(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                                     json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        if not json.load(response).get("ok"):
            raise RuntimeError("telegram")


def mail(text: str, contact: str, when: str) -> None:
    """운영자가 자기 메일로 자신에게 보낸다. 방문자가 적은 주소로는 보내지 않고 답장 주소로만 넣는다."""
    owner = os.environ["MAIL_ADDRESS"]
    message = EmailMessage()
    message["From"] = message["To"] = owner
    message["Subject"] = "[계약서 문의] " + " ".join(text.split())[:50]
    if EMAIL.fullmatch(contact):
        message["Reply-To"] = contact
    message.set_content(f"{text}\n\n연락처: {contact or '적지 않음'}\n{when}\n")
    deliver(message)


def mail_ready() -> bool:
    return bool(os.getenv("MAIL_ADDRESS") and os.getenv("MAIL_PASSWORD"))


def deliver(message: EmailMessage) -> None:
    with smtplib.SMTP_SSL(os.getenv("MAIL_HOST") or "smtp.naver.com", 465, timeout=10) as server:
        server.login(os.environ["MAIL_ADDRESS"], os.environ["MAIL_PASSWORD"])
        server.send_message(message)


def send(text: str, contact: str, address: str) -> None:
    """설정된 곳에 모두 보낸다. 한 곳이라도 성공하면 접수된 것으로 본다."""
    now = time.time()
    _count(address, now)
    when = f"{datetime.fromtimestamp(now, SEOUL):%m/%d %H:%M}"

    def attempt(channel) -> bool:
        try:
            channel(text, contact, when)
            return True
        except Exception as error:  # noqa: BLE001 — 문의 내용과 비밀값이 섞일 수 있어 종류만 남긴다
            log.error("%s failed: %s", channel.__name__, type(error).__name__)
            return False

    with ThreadPoolExecutor(2) as pool:
        if not any(list(pool.map(attempt, _channels()))):
            raise RuntimeError("feedback")
