"""통과한 판정을 잠시 기억했다가, 글자가 같은 조항이 다시 오면 모델을 부르지 않고 쓴다.

메모리에만 두므로 서비스를 다시 시작하면 비워진다. 모델·프롬프트·법령이 바뀌는 것도 그때뿐이라 옛 판정이 남지 않는다.
다른 사용자의 계약서에도 쓰이므로, 계약서마다 뜻이 달라지는 조항이나 다른 조항의 내용이 섞인 판정은 기억하지 않는다.
"""

import re
import threading
import time
from collections import OrderedDict
from hashlib import sha256

KEEP_SECONDS = 24 * 3600
LIMIT = 1000

# 다른 조항이나 붙임 문서에 기대는 말. 넓게 잡는다. 잘못 걸려도 한 번 더 검토할 뿐이다.
REFERENCE = re.compile(
    r"\d+\s*[조항]|제\s*\d+\s*호"
    r"|(?<![가-힣])[전본동]\s?[조항호](?:$|[^가-힣]|[의에을를은는이가과와])"
    r"|(?<![가-힣])위(?:의|와)?\s"
    r"|상기|전술|앞의|앞서|앞\s?조항|아래|다음|별지|별첨|첨부|해당|당해")


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+", text.replace(",", "")))


def _pieces(text: str) -> set[str]:
    """이름이나 건물명에 조사가 붙어도 찾도록 낱말을 세 글자씩 자른다."""
    return {word[i:i + 3] for word in re.findall(r"[가-힣A-Za-z]+", text) for i in range(len(word) - 2)}


def reusable(clause: dict, draft: dict, evidence: list[str], clauses: list[dict], articles: dict, common: str = "") -> bool:
    """이 판정을 다른 계약서에 그대로 써도 되는가."""
    if REFERENCE.search(clause["text"]):
        return False
    written = f"{draft['reason']} {draft['suggestion']}"
    law = " ".join(f"{i} {articles[i]['title']} {articles[i]['text']}" for i in evidence)
    if _numbers(written) - _numbers(f"{clause['text']} {law}"):
        return False
    others = " ".join(c["text"] for c in clauses if c["id"] != clause["id"])
    shared = _pieces(written) & _pieces(others)
    if not shared:
        return True
    known = re.sub(r"\s", "", " ".join([clause["text"], common, *(f"{a['title']} {a['text']}" for a in articles.values())]))
    return all(piece in known for piece in shared)


class Cache:
    def __init__(self, common: str = "", keep: float = KEEP_SECONDS, limit: int = LIMIT, clock=time.monotonic):
        self._common, self._keep, self._limit, self._clock = common, keep, limit, clock
        self._items: OrderedDict[str, tuple[float, dict]] = OrderedDict()  # 오래된 것이 앞
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._items)

    @staticmethod
    def _key(text: str) -> str:
        return sha256(" ".join(text.split()).encode()).hexdigest()

    def _expire(self) -> None:
        while self._items and self._clock() - next(iter(self._items.values()))[0] >= self._keep:
            self._items.popitem(last=False)

    def get(self, text: str) -> dict | None:
        with self._lock:
            self._expire()
            found = self._items.get(self._key(text))
        return found[1] if found else None

    def put(self, clause: dict, draft: dict, evidence: list[str], clauses: list[dict], articles: dict) -> None:
        if not reusable(clause, draft, evidence, clauses, articles, self._common):
            return
        key = self._key(clause["text"])
        with self._lock:
            self._expire()
            self._items.pop(key, None)
            self._items[key] = (self._clock(), {"draft": draft, "evidence": evidence})
            while len(self._items) > self._limit:
                self._items.popitem(last=False)
