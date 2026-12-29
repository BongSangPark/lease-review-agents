"""앱에 넣어 둔 조문이 지금 시행 중인 법과 같은지 법제처 공식 MCP 서버에 물어 확인한다.

AI 모델은 쓰지 않는다. 조문을 자동으로 바꾸지도 않는다. 판정이 갑자기 달라질 수 있으므로 사람이 보고 바꾼다.
법제처에는 법령 이름과 조문 번호만 보낸다.
"""

import json
import logging
import os
import re
import threading
import time
import urllib.request
from hashlib import sha256
from pathlib import Path

from . import metrics
from .config import DATA

URL = "https://www.law.go.kr/lawmcp"
PROTOCOL = "2025-06-18"
DAY, HOUR = 86400, 3600
PAGE = 100
# 앱이 다루는 조문의 범위. 계약 조항 검토와 무관한 위원회 조직·조정 절차 조문은 뺀다
COVERED = {
    "주택임대차보호법": lambda n: n <= 13 or n == 30,
    "주택임대차보호법 시행령": lambda n: 8 <= n <= 11,
    "민법": lambda n: 618 <= n <= 654,
}
_ID = re.compile(r"(.+) 제(\d+)조(?:의(\d+))?")
_MARKS = re.compile(r"<(?:개정|신설|단서|시행|삭제)[^>]*>|\[(?:전문개정|본조신설|제목개정|시행일)[^\]]*\]|\s")
_SIGNS = str.maketrans("ㆍ‘’“”", "·''\"\"")
_running = threading.Lock()
log = logging.getLogger(__name__)


class LawError(RuntimeError):
    """법제처 응답을 믿고 비교할 수 없다."""


class Busy(RuntimeError):
    """이미 확인하고 있다."""


def parse(raw: str) -> dict:
    """JSON 하나로 오는 답과 이벤트 스트림으로 오는 답을 모두 읽는다."""
    lines = [line[5:] for line in raw.splitlines() if line.startswith("data:")]
    try:
        return json.loads(lines[-1] if lines else raw)["result"]
    except (ValueError, KeyError, TypeError):
        raise LawError("법제처 응답을 읽을 수 없습니다.") from None


def connect():
    """법제처 MCP에 접속해 call(도구 이름, **인자) 함수를 돌려준다."""
    headers = {"content-type": "application/json", "accept": "application/json, text/event-stream"}

    def post(method: str, params: dict | None = None, number: int | None = 1) -> str:
        body = {"jsonrpc": "2.0", "method": method, **({"params": params} if params else {}), **({"id": number} if number else {})}
        with urllib.request.urlopen(urllib.request.Request(URL, json.dumps(body).encode(), headers), timeout=20) as response:
            if session := response.headers.get("mcp-session-id"):
                headers["mcp-session-id"] = session
            return response.read(5_000_000).decode()

    opened = parse(post("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "law-check", "version": "1"}}))
    headers["mcp-protocol-version"] = opened["protocolVersion"]
    post("notifications/initialized", number=None)

    def call(tool: str, **given) -> dict:
        result = parse(post("tools/call", {"name": tool, "arguments": given}))
        try:
            answer = json.loads(result["content"][0]["text"])
        except (ValueError, KeyError, IndexError, TypeError):
            answer = None
        if result.get("isError") or not isinstance(answer, dict):
            raise LawError("법제처 응답을 읽을 수 없습니다.")
        return answer

    return call


def articles() -> list[dict]:
    return json.loads((DATA / "index.json").read_text(encoding="utf-8"))["articles"]


def covered(article_id: str) -> bool:
    match = _ID.fullmatch(article_id)
    return bool(match) and match[1] in COVERED and COVERED[match[1]](int(match[2]))


def _plain(text: str) -> str:
    return _MARKS.sub("", text).translate(_SIGNS)


def _lines(part: dict) -> list[str]:
    """조 → 항 → 호 → 목 순서로 글을 모은다."""
    return [part.get("본문") or part.get("내용") or "",
            *(line for level in ("항", "호", "목") for child in part.get(level) or [] for line in _lines(child))]


def _date(raw: str) -> str:
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"


def _listed(law: str, call) -> set[str]:
    """지금 시행 중인 법에서 앱이 다루는 범위에 있는 조문."""
    found, offset = set(), 0
    while True:
        page = call("get_article_list", law_name=law, offset=offset, limit=PAGE)
        rows = page["조문목록"]
        found |= {f"{law} {row['조문']}" for row in rows if not row.get("삭제")}
        offset += len(rows)
        if not rows or offset >= page["조문수"]:
            return {article for article in found if covered(article)}


def compare(ours: list[dict], call) -> dict:
    known = {article["id"] for article in ours}
    result = {"total": len(ours), "changed": [], "removed": [], "added": [], "upcoming": [], "laws": []}
    try:
        for law in dict.fromkeys(_ID.fullmatch(article["id"])[1] for article in ours):
            info = call("get_law_info", law_name=law)
            now = info["현행_시행본"]
            result["laws"].append({"name": law, "effective": _date(now["시행일자"]), "number": now["공포번호"]})
            for plan in info.get("시행예정") or []:
                rows = call("get_upcoming_changes", law_name=law, ef_yd=plan["ef_yd"])["대비"]["변경조문"]
                names = dict.fromkeys(f"{law} {row['조문'].split('(')[0].strip()}" for row in rows)
                if touched := [name for name in names if name in known or covered(name)]:
                    result["upcoming"].append({"law": law, "date": _date(plan["시행일자"]), "articles": touched})
            listed = _listed(law, call)
            result["added"] += sorted(listed - known)
            for article in ours:
                name, number, branch = _ID.fullmatch(article["id"]).groups()
                if name != law:
                    continue
                if article["id"] not in listed:
                    result["removed"].append(article["id"])
                    continue
                answer = call("get_article", law_name=law, no=int(number), **({"branch": branch} if branch else {}))
                if not answer.get("본문"):
                    raise LawError("조문 본문이 없습니다.")
                if _plain("".join(_lines(answer))) != _plain(article["text"]):
                    result["changed"].append(article["id"])
    except (KeyError, TypeError, AttributeError) as error:
        raise LawError(f"법제처 응답 형식이 다릅니다: {type(error).__name__}") from None
    return result


def _path() -> Path:
    return metrics.path().with_name("law-check.json")


def _print(ours: list[dict]) -> str:
    return sha256(json.dumps([[a["id"], a["text"]] for a in ours]).encode()).hexdigest()


def load() -> dict | None:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def run(ours: list[dict], call=None) -> dict:
    """확인하고 결과를 남긴다. 실패하면 마지막으로 성공한 결과에 오류만 덧붙인다."""
    if not _running.acquire(blocking=False):
        raise Busy
    try:
        now = time.time()
        try:
            state = {**compare(ours, call or connect()), "at": now, "tried": now, "error": "", "print": _print(ours)}
        except Exception as error:  # noqa: BLE001 — 법제처가 멈춰도 검토는 계속되어야 한다
            log.warning("law check failed: %s", type(error).__name__)
            state = {"at": None, **(load() or {}), "tried": now, "error": type(error).__name__}
        temporary = _path().with_suffix(".tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, _path())
        return state
    finally:
        _running.release()


def wait_seconds(state: dict | None, ours: list[dict], now: float) -> float:
    """다음 확인까지 남은 시간. 하루에 한 번, 실패했으면 한 시간 뒤."""
    if state is None:
        return 0
    if state["error"]:
        return max(0, state["tried"] + HOUR - now)
    if state.get("print") != _print(ours):
        return 0
    return max(0, state["at"] + DAY - now)


def watch(stop: threading.Event) -> None:
    """서비스가 켜져 있는 동안 뒤에서 확인한다."""
    while not stop.is_set():
        try:
            ours = articles()
            left = wait_seconds(load(), ours, time.time())
            if not left:
                run(ours)
                left = 60
        except Exception as error:  # noqa: BLE001 — 기록하지 못해도 다음에 다시 본다
            log.warning("law check stopped: %s", type(error).__name__)
            left = HOUR
        stop.wait(min(left, HOUR))
