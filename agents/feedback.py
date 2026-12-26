"""문의/개선을 운영자의 텔레그램으로 보낸다. 서버에는 저장하지 않는다."""

import json
import os
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

MIN_CHARS, MAX_CHARS, MAX_CONTACT = 5, 1000, 100
WINDOW, PER_ADDRESS, PER_DAY = 600, 5, 50
SEOUL = timezone(timedelta(hours=9))

_recent: list[tuple[float, str]] = []  # (시각, 주소). 메모리에만 두고 하루가 지나면 지운다
_lock = threading.Lock()


class TooMany(Exception):
    pass


def ready() -> bool:
    return bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))


def _count(address: str, now: float) -> None:
    """누구나 쓸 수 있으므로 한 주소와 하루 전체에 한도를 둔다."""
    with _lock:
        _recent[:] = [r for r in _recent if r[0] > now - 86400]
        if len(_recent) >= PER_DAY or sum(a == address and at > now - WINDOW for at, a in _recent) >= PER_ADDRESS:
            raise TooMany
        _recent.append((now, address))


def send(text: str, contact: str, address: str) -> None:
    now = time.time()
    _count(address, now)
    lines = ["📮 전월세 계약서 검토 문의/개선"]
    if contact:
        lines.append(f"연락처: {contact}")
    lines += [f"{datetime.fromtimestamp(now, SEOUL):%m/%d %H:%M}", "", text]
    body = {"chat_id": int(os.environ["TELEGRAM_CHAT_ID"]), "text": "\n".join(lines), "link_preview_options": {"is_disabled": True}}
    request = urllib.request.Request(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                                     json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        if not json.load(response).get("ok"):
            raise RuntimeError("telegram")
